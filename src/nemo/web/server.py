"""FastAPI + WebSocket server bound strictly to 127.0.0.1 with token & Origin checks."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hmac
from pathlib import Path
import secrets
from typing import Any
from urllib.parse import urlparse
import uuid

from fastapi import (
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from nemo import __version__
from nemo.agent import AgentCallbacks, AgentSession
from nemo.audit import AuditLogger, get_audit_log_path
from nemo.config import (
    ALT_MODEL,
    NemoConfig,
    get_api_key,
    get_config_path,
    get_mcp_config_path,
    get_skills_dirs,
    load_config,
    save_config,
)
from nemo.llm import NemotronClient
from nemo.mcp_manager import MCPManager
from nemo.memory import (
    SessionStore,
    append_memory_line,
    get_db_path,
    get_memory_md_path,
    load_memory_text,
    new_session_id,
)
from nemo.ratelimit import SharedRateLimiter, get_shared_limiter
from nemo.safety import (
    ApprovalRequest,
    PathSafetyError,
    SafetyPolicy,
    check_sensitive_file_access,
    resolve_in_roots,
)
from nemo.skills import SkillRegistry, build_load_skill_tool
from nemo.tools import build_builtin_tools

STATIC_DIR = Path(__file__).resolve().parent / "static"
TOKEN_COOKIE_NAME = "nemo_token"

_STATIC_MEDIA_TYPES = {
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}

THINKING_PRESETS: dict[str, tuple[bool, int]] = {
    "off": (False, 0),
    "fast": (True, 512),
    "balanced": (True, 1024),
    "deep": (True, 4096),
}


def _thinking_level_for_session(enable: bool, budget: int) -> str:
    if not enable or budget <= 0:
        return "off"
    if budget <= 512:
        return "fast"
    if budget <= 1536:
        return "balanced"
    return "deep"


class _StreamBatcher:
    """Coalesces tiny token deltas into ~60ms WebSocket batches to keep browser UI snappy."""

    def __init__(self, send_fn: Any, interval: float = 0.06) -> None:
        self._send_fn = send_fn
        self._interval = interval
        self._reasoning: list[str] = []
        self._content: list[str] = []
        self._timer: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    async def _delayed_flush(self) -> None:
        await asyncio.sleep(self._interval)
        await self.flush()

    def _ensure_timer(self) -> None:
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._delayed_flush())

    async def push_reasoning(self, delta: str) -> None:
        if not delta:
            return
        async with self._lock:
            self._reasoning.append(delta)
            self._ensure_timer()

    async def push_content(self, delta: str) -> None:
        if not delta:
            return
        async with self._lock:
            self._content.append(delta)
            self._ensure_timer()

    async def flush(self) -> None:
        async with self._lock:
            if self._timer and not self._timer.done() and self._timer is not asyncio.current_task():
                self._timer.cancel()
            self._timer = None
            r_text = "".join(self._reasoning)
            c_text = "".join(self._content)
            self._reasoning.clear()
            self._content.clear()
        if r_text:
            await self._send_fn("reasoning", delta=r_text)
        if c_text:
            await self._send_fn("content", delta=c_text)


def ensure_web_token(config_path: Path | None = None) -> tuple[NemoConfig, str]:
    """Load config and generate/persist a random web access token on first run."""
    path = config_path or get_config_path()
    cfg = load_config(path)
    if not cfg.web_token:
        cfg.web_token = secrets.token_urlsafe(24)
        save_config(cfg, path)
    return cfg, cfg.web_token


def is_allowed_origin(
    origin: str | None,
    expected_port: int | None = None,
    allowed_extension_ids: list[str] | None = None,
) -> bool:
    """Validate that a browser Origin header comes from localhost or an allowed extension."""
    if origin is None:
        return True
    cleaned = origin.strip()
    if not cleaned or cleaned.lower() == "null":
        return False
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme == "chrome-extension":
        allowed = {eid.strip().lower() for eid in (allowed_extension_ids or []) if eid.strip()}
        return bool(host and host in allowed)
    if scheme not in {"http", "https"}:
        return False
    if host not in {"127.0.0.1", "localhost"}:
        return False
    if expected_port is not None and parsed.port is not None and parsed.port != expected_port:
        return False
    return True


def _extract_token(request: Request, token_param: str | None = None) -> str:
    if token_param:
        return token_param.strip()
    cookie = request.cookies.get(TOKEN_COOKIE_NAME)
    if cookie:
        return cookie.strip()
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    header_tok = request.headers.get("x-nemo-token")
    if header_tok:
        return header_tok.strip()
    return ""


def _tokens_match(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)


def _require_http_token(request: Request, expected_token: str, token_param: str | None = None) -> None:
    provided = _extract_token(request, token_param=token_param)
    if not _tokens_match(provided, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Nemo web access token.",
        )


class MemoryNotePayload(BaseModel):
    text: str


@dataclass
class _AppDeps:
    config: NemoConfig
    token: str
    store: SessionStore
    audit: AuditLogger
    memory_path: Path
    skill_registry: SkillRegistry
    rate_limiter: SharedRateLimiter
    mcp_manager: MCPManager | None
    llm_override: NemotronClient | None = None
    disable_mcp: bool = False


def create_app(
    config: NemoConfig | None = None,
    config_path: Path | None = None,
    session_store: SessionStore | None = None,
    audit_logger: AuditLogger | None = None,
    memory_path: Path | None = None,
    rate_limiter: SharedRateLimiter | None = None,
    llm_client: NemotronClient | None = None,
    disable_mcp: bool = False,
) -> FastAPI:
    """Create the FastAPI application for Nemo's local Web UI."""
    if config is not None:
        cfg = config
        if not cfg.web_token:
            cfg.web_token = secrets.token_urlsafe(24)
        token = cfg.web_token
    else:
        cfg, token = ensure_web_token(config_path)

    limiter = rate_limiter or get_shared_limiter(
        max_rpm=cfg.rpm_limit, min_gap=cfg.min_request_gap
    )
    store = session_store or SessionStore(get_db_path())
    audit = audit_logger or AuditLogger(get_audit_log_path())
    mem_path = memory_path or get_memory_md_path()
    skills = SkillRegistry(get_skills_dirs(cfg))
    mcp_mgr = None if disable_mcp else MCPManager(cfg, mcp_config_path=get_mcp_config_path(cfg))

    deps = _AppDeps(
        config=cfg,
        token=token,
        store=store,
        audit=audit,
        memory_path=mem_path,
        skill_registry=skills,
        rate_limiter=limiter,
        mcp_manager=mcp_mgr,
        llm_override=llm_client,
        disable_mcp=disable_mcp,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if deps.mcp_manager is not None:
            await deps.mcp_manager.close()

    app = FastAPI(title="Pinkesh's Nemo", version=__version__, lifespan=lifespan)
    app.state.deps = deps

    @app.middleware("http")
    async def _extension_cors_and_csp(request: Request, call_next: Any) -> Response:
        origin = request.headers.get("origin")
        is_ext_origin = False
        if origin:
            parsed_orig = urlparse(origin.strip())
            if (parsed_orig.scheme or "").lower() == "chrome-extension":
                is_ext_origin = is_allowed_origin(
                    origin,
                    expected_port=deps.config.web_port,
                    allowed_extension_ids=deps.config.allowed_extension_ids,
                )
        if request.method == "OPTIONS" and is_ext_origin and origin:
            return Response(
                status_code=204,
                headers={
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-Nemo-Token",
                    "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
                    "Vary": "Origin",
                },
            )
        response = await call_next(request)
        if is_ext_origin and origin:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        return response

    @app.get("/", response_class=HTMLResponse)
    async def index(
        request: Request,
        token_q: str | None = Query(default=None, alias="token"),
    ) -> Response:
        _require_http_token(request, deps.token, token_param=token_q)
        html_path = STATIC_DIR / "index.html"
        html_text = html_path.read_text(encoding="utf-8")
        try:
            ver = str(
                int(
                    max(
                        (STATIC_DIR / "app.js").stat().st_mtime,
                        (STATIC_DIR / "styles.css").stat().st_mtime,
                    )
                )
            )
            html_text = html_text.replace('/static/styles.css"', f'/static/styles.css?v={ver}"')
            html_text = html_text.replace('/static/app.js"', f'/static/app.js?v={ver}"')
        except OSError:
            pass
        resp = HTMLResponse(html_text)
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = (
            "frame-ancestors 'self' chrome-extension://*"
        )
        resp.set_cookie(
            key=TOKEN_COOKIE_NAME,
            value=deps.token,
            httponly=True,
            samesite="lax",
            path="/",
        )
        return resp

    @app.get("/static/{filename}")
    async def static_asset(request: Request, filename: str) -> Response:
        _require_http_token(request, deps.token)
        if "/" in filename or "\\" in filename or ".." in filename:
            raise HTTPException(status_code=404, detail="Not found")
        target = (STATIC_DIR / filename).resolve()
        if STATIC_DIR.resolve() not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        media_type = _STATIC_MEDIA_TYPES.get(target.suffix.lower())
        headers = (
            {"Cache-Control": "no-cache, no-store, must-revalidate"}
            if target.suffix.lower() in {".js", ".css", ".html"}
            else None
        )
        return FileResponse(target, media_type=media_type, headers=headers)

    @app.get("/api/health")
    async def api_health(request: Request) -> JSONResponse:
        _require_http_token(request, deps.token)
        return JSONResponse(
            {
                "version": __version__,
                "model": deps.config.model,
                "alt_model": deps.config.alt_model,
                "mode": deps.config.mode,
                "rpm_used": deps.rate_limiter.requests_in_window(),
                "rpm_limit": deps.config.rpm_limit,
                "allowed_roots": [str(r) for r in deps.config.resolved_roots()],
                "has_api_key": bool(deps.llm_override or get_api_key()),
            }
        )

    @app.get("/api/sessions")
    async def api_list_sessions(request: Request) -> JSONResponse:
        _require_http_token(request, deps.token)
        items = [
            {
                "id": s.id,
                "title": s.title,
                "mode": s.mode,
                "model": s.model,
                "updated_at": s.updated_at,
                "message_count": s.message_count,
            }
            for s in deps.store.list_sessions(limit=50)
        ]
        return JSONResponse({"sessions": items})

    @app.get("/api/sessions/{session_id}")
    async def api_get_session(request: Request, session_id: str) -> JSONResponse:
        _require_http_token(request, deps.token)
        loaded = deps.store.load_session(session_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Session not found")
        summary, messages = loaded
        return JSONResponse(
            {
                "session": {
                    "id": summary.id,
                    "title": summary.title,
                    "mode": summary.mode,
                    "model": summary.model,
                    "updated_at": summary.updated_at,
                },
                "messages": messages,
            }
        )

    @app.delete("/api/sessions/{session_id}")
    async def api_delete_session(request: Request, session_id: str) -> JSONResponse:
        _require_http_token(request, deps.token)
        if not deps.store.delete_session(session_id):
            raise HTTPException(status_code=404, detail="Session not found")
        return JSONResponse({"deleted": True})

    @app.get("/api/memory")
    async def api_get_memory(request: Request) -> JSONResponse:
        _require_http_token(request, deps.token)
        return JSONResponse({"text": load_memory_text(deps.memory_path)})

    @app.post("/api/memory")
    async def api_add_memory(request: Request, payload: MemoryNotePayload) -> JSONResponse:
        _require_http_token(request, deps.token)
        cleaned = payload.text.strip()
        if not cleaned:
            raise HTTPException(status_code=400, detail="Memory note cannot be empty.")
        append_memory_line(cleaned, deps.memory_path)
        return JSONResponse({"text": load_memory_text(deps.memory_path)})

    @app.get("/api/audit")
    async def api_get_audit(request: Request, limit: int = 50) -> JSONResponse:
        _require_http_token(request, deps.token)
        return JSONResponse({"entries": deps.audit.read_recent(limit=min(limit, 200))})

    @app.get("/api/files/download")
    async def api_download_file(
        request: Request,
        path: str = Query(...),
        inline: bool = Query(default=False),
    ) -> Response:
        _require_http_token(request, deps.token)
        try:
            target = resolve_in_roots(path, deps.config.resolved_roots())
        except PathSafetyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if err := check_sensitive_file_access(target):
            raise HTTPException(status_code=403, detail=err)
        if not target.is_file():
            raise HTTPException(status_code=404, detail="File not found")
        disposition = "inline" if inline else "attachment"
        return FileResponse(
            target,
            filename=target.name,
            headers={"Content-Disposition": f'{disposition}; filename="{target.name}"'},
        )

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if not is_allowed_origin(
            origin,
            expected_port=deps.config.web_port,
            allowed_extension_ids=deps.config.allowed_extension_ids,
        ):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        provided_tok = (
            websocket.query_params.get("token")
            or websocket.cookies.get(TOKEN_COOKIE_NAME)
            or ""
        ).strip()
        if not _tokens_match(provided_tok, deps.token):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        session_id_q = (websocket.query_params.get("session_id") or "").strip() or None
        await websocket.accept()
        await _handle_ws_session(websocket, deps, initial_session_id=session_id_q)

    return app


def _build_session_for_ws(
    deps: _AppDeps,
    approve_fn: Any,
    session_id: str | None = None,
    mode: str | None = None,
    model: str | None = None,
) -> AgentSession:
    cfg = deps.config
    llm = deps.llm_override
    if llm is None:
        api_key = get_api_key()
        if not api_key:
            raise RuntimeError(
                "Missing NVIDIA API key. Run `nemo login`, paste it in .env, or set `$env:NVIDIA_API_KEY`."
            )
        llm = NemotronClient(cfg, api_key=api_key, rate_limiter=deps.rate_limiter)

    use_mode = mode or cfg.mode
    use_model = model or cfg.model
    if session_id:
        loaded = deps.store.load_session(session_id)
        if loaded is not None:
            summary, _ = loaded
            if mode is None and summary.mode in {"readonly", "edit"}:
                use_mode = summary.mode
            if model is None and summary.model:
                use_model = (
                    deps.config.alt_model or ALT_MODEL
                    if summary.model == "nvidia/nemotron-3-super-120b-a12b"
                    else summary.model
                )

    safety = SafetyPolicy(
        mode=use_mode,  # type: ignore[arg-type]
        allowed_roots=cfg.resolved_roots(),
        allowed_hosts=cfg.allowed_hosts,
        approve_fn=approve_fn,
        approval_policy=cfg.approval_policy,  # type: ignore[arg-type]
    )
    tools = build_builtin_tools(
        safety=safety,
        max_tool_chars=cfg.max_tool_chars,
        command_timeout=cfg.command_timeout,
    )
    skill_tool = build_load_skill_tool(deps.skill_registry)
    tools[skill_tool.name] = skill_tool

    return AgentSession(
        config=cfg,
        llm=llm,
        safety=safety,
        tools=tools,
        model=use_model,
        enable_thinking=cfg.enable_thinking,
        skill_registry=deps.skill_registry,
        mcp_manager=deps.mcp_manager,
        session_id=session_id or new_session_id(),
        session_store=deps.store,
        audit_logger=deps.audit,
        memory_path=deps.memory_path,
    )


async def _handle_ws_session(
    websocket: WebSocket,
    deps: _AppDeps,
    initial_session_id: str | None = None,
) -> None:
    send_lock = asyncio.Lock()
    pending_approvals: dict[str, asyncio.Future[bool]] = {}
    active_task: asyncio.Task[Any] | None = None
    cancel_event = asyncio.Event()

    async def send_event(event_type: str, **payload: Any) -> None:
        msg = {
            "type": event_type,
            "rpm_used": deps.rate_limiter.requests_in_window(),
            "rpm_limit": deps.config.rpm_limit,
            **payload,
        }
        async with send_lock:
            await websocket.send_json(msg)

    async def approve_via_ws(req: ApprovalRequest) -> bool:
        req_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        pending_approvals[req_id] = fut
        try:
            await send_event(
                "approval_request",
                request_id=req_id,
                tool=req.tool_name,
                args=req.args,
                reason=req.reason,
                summary=req.summary,
            )
            return await fut
        except asyncio.CancelledError:
            return False
        finally:
            pending_approvals.pop(req_id, None)

    try:
        session = _build_session_for_ws(deps, approve_via_ws, session_id=initial_session_id)
    except Exception as exc:
        await send_event("error", message=str(exc))
        await websocket.close()
        return

    await send_event(
        "ready",
        session_id=session.session_id,
        mode=session.safety.mode,
        model=session.model,
        alt_model=deps.config.alt_model,
        max_steps=deps.config.max_steps,
        thinking=_thinking_level_for_session(
            session.enable_thinking, session.reasoning_budget
        ),
    )

    def _cancel_active() -> None:
        cancel_event.set()
        for fut in list(pending_approvals.values()):
            if not fut.done():
                fut.set_result(False)
        if active_task and not active_task.done():
            active_task.cancel()

    async def _run_chat_turn(text: str) -> None:
        nonlocal active_task
        batcher = _StreamBatcher(send_event, interval=0.06)

        async def _flushed_event(ev_type: str, **kw: Any) -> None:
            await batcher.flush()
            await send_event(ev_type, **kw)

        callbacks = AgentCallbacks(
            on_step=lambda step, max_steps: _flushed_event(
                "step", step=step, max_steps=max_steps
            ),
            on_reasoning=batcher.push_reasoning,
            on_content=batcher.push_content,
            on_tool_start=lambda name, args: _flushed_event(
                "tool_start", tool=name, args=args
            ),
            on_tool_end=lambda name, result: _flushed_event(
                "tool_end", tool=name, result=result[:600], length=len(result)
            ),
            on_rate_limit=lambda sec, attempt: _flushed_event(
                "rate_limit", seconds_left=sec, attempt=attempt
            ),
            on_status=lambda msg: _flushed_event("status", message=msg),
        )
        try:
            result = await session.run_turn(
                text, callbacks=callbacks, cancel_event=cancel_event
            )
            await batcher.flush()
            await send_event(
                "turn_end",
                session_id=session.session_id,
                steps=result.steps,
                stopped_reason=result.stopped_reason,
                answer=result.answer,
            )
        except asyncio.CancelledError:
            await batcher.flush()
            await send_event(
                "turn_end",
                session_id=session.session_id,
                steps=0,
                stopped_reason="cancelled",
                answer="",
            )
        except Exception as exc:
            await batcher.flush()
            await send_event("error", message=str(exc))
        finally:
            await batcher.flush()
            cancel_event.clear()
            active_task = None

    try:
        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "ping":
                await send_event("pong")
                continue

            if msg_type == "approval_response":
                req_id = str(data.get("request_id", ""))
                approved = bool(data.get("approved", False))
                if approved and bool(data.get("allow_session", False)):
                    session.safety.session_allow_edits = True
                fut = pending_approvals.get(req_id)
                if fut and not fut.done():
                    fut.set_result(approved)
                continue

            if msg_type == "stop":
                _cancel_active()
                continue

            if msg_type == "set_mode":
                new_mode = str(data.get("mode", "")).strip().lower()
                if new_mode in {"readonly", "edit"}:
                    session.set_mode(new_mode)  # type: ignore[arg-type]
                    await send_event("state", mode=session.safety.mode, model=session.model)
                continue

            if msg_type == "set_model":
                new_model = str(data.get("model", "")).strip()
                if new_model:
                    session.model = new_model
                    await send_event("state", mode=session.safety.mode, model=session.model)
                continue

            if msg_type == "set_thinking":
                level = str(data.get("level", "")).strip().lower()
                if level in THINKING_PRESETS:
                    en, bgt = THINKING_PRESETS[level]
                    session.set_thinking(en, bgt)
                    await send_event(
                        "state",
                        mode=session.safety.mode,
                        model=session.model,
                        thinking=level,
                    )
                continue

            if msg_type == "remember":
                note = str(data.get("text", "")).strip()
                if note:
                    session.remember(note)
                    await send_event("status", message="Saved note to memory.md")
                continue

            if msg_type == "select_session":
                if active_task and not active_task.done():
                    _cancel_active()
                    try:
                        await active_task
                    except Exception:
                        pass
                target_sid = data.get("session_id")
                session = _build_session_for_ws(
                    deps,
                    approve_via_ws,
                    session_id=str(target_sid) if target_sid else None,
                )
                await send_event(
                    "session_loaded",
                    session_id=session.session_id,
                    mode=session.safety.mode,
                    model=session.model,
                    messages=session.messages[1:],
                )
                continue

            if msg_type == "chat":
                if active_task and not active_task.done():
                    await send_event("error", message="A turn is already running. Click Stop first.")
                    continue
                user_text = str(data.get("text", "")).strip()
                if not user_text:
                    continue
                if req_mode := data.get("mode"):
                    if req_mode in {"readonly", "edit"} and req_mode != session.safety.mode:
                        session.set_mode(req_mode)
                if req_model := data.get("model"):
                    if str(req_model).strip():
                        session.model = str(req_model).strip()
                if req_thinking := data.get("thinking"):
                    lvl = str(req_thinking).strip().lower()
                    if lvl in THINKING_PRESETS:
                        en, bgt = THINKING_PRESETS[lvl]
                        session.set_thinking(en, bgt)
                cancel_event.clear()
                active_task = asyncio.create_task(_run_chat_turn(user_text))

    except WebSocketDisconnect:
        _cancel_active()
    except Exception:
        _cancel_active()
