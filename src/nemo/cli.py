"""Command-line interface for Nemo (`nemo`)."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
from getpass import getpass
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any
import webbrowser

from nemo import __version__
from nemo.agent import AgentCallbacks, AgentSession, format_tool_preview
from nemo.audit import AuditLogger, get_audit_log_path
from nemo.config import (
    NemoConfig,
    delete_api_key,
    get_api_key,
    get_config_path,
    get_mcp_config_path,
    get_skills_dirs,
    load_config,
    save_api_key,
    set_config_value,
)
from nemo.doctor import run_doctor
from nemo.llm import NemotronClient
from nemo.mcp_manager import MCPManager
from nemo.memory import (
    SessionStore,
    get_db_path,
    get_memory_md_path,
    load_memory_text,
)
from nemo.ratelimit import get_shared_limiter
from nemo.safety import ApprovalRequest, SafetyPolicy
from nemo.skills import SkillRegistry, build_load_skill_tool
from nemo.tools import build_builtin_tools


class ConsoleStyle:
    """UTF-8 and ANSI color helper with --no-color fallback."""

    def __init__(self, use_color: bool = True) -> None:
        is_tty = bool(sys.stdout is not None and hasattr(sys.stdout, "isatty") and sys.stdout.isatty())
        self.use_color = use_color and is_tty and "NO_COLOR" not in os.environ
        if self.use_color and sys.platform == "win32":
            _enable_windows_ansi()

    def dim(self, text: str) -> str:
        return f"\033[2m{text}\033[0m" if self.use_color else text

    def cyan(self, text: str) -> str:
        return f"\033[36m{text}\033[0m" if self.use_color else text

    def green(self, text: str) -> str:
        return f"\033[32m{text}\033[0m" if self.use_color else text

    def yellow(self, text: str) -> str:
        return f"\033[33m{text}\033[0m" if self.use_color else text

    def red(self, text: str) -> str:
        return f"\033[31m{text}\033[0m" if self.use_color else text

    def bold(self, text: str) -> str:
        return f"\033[1m{text}\033[0m" if self.use_color else text


def _enable_windows_ansi() -> None:
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def _configure_utf8_streams() -> None:
    # Under pythonw.exe (Task Scheduler / Desktop shortcut), stdout/stderr are None.
    if sys.stdout is None or sys.stderr is None:
        from nemo.config import get_data_dir

        log_target: Any
        try:
            log_path = get_data_dir() / "service.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            mode = "w" if (log_path.exists() and log_path.stat().st_size > 262_144) else "a"
            log_target = log_path.open(mode, encoding="utf-8", errors="replace")
        except OSError:
            log_target = open(os.devnull, "w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log_target
        if sys.stderr is None:
            sys.stderr = log_target
        return

    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--dir",
        action="append",
        default=argparse.SUPPRESS,
        help="Allowed folder root (repeatable; defaults to current directory).",
    )
    common.add_argument(
        "--mode",
        choices=["readonly", "edit"],
        default=argparse.SUPPRESS,
        help="Permission mode: readonly (default) or edit.",
    )
    common.add_argument(
        "--model",
        default=argparse.SUPPRESS,
        help="Override Nemotron model slug.",
    )
    common.add_argument(
        "--no-thinking",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Disable reasoning output.",
    )
    common.add_argument(
        "--no-color",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Disable ANSI terminal colors.",
    )

    parser = argparse.ArgumentParser(
        prog="nemo",
        description="Nemo: personal local AI agent powered by NVIDIA Nemotron.",
        parents=[common],
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )

    sub = parser.add_subparsers(dest="command")

    run_p = sub.add_parser("run", parents=[common], help="Run a one-shot task.")
    run_p.add_argument("task", help="Task prompt for Nemo.")

    sub.add_parser("login", parents=[common], help="Store NVIDIA_API_KEY in Windows Credential Manager.")
    sub.add_parser("logout", parents=[common], help="Remove stored NVIDIA_API_KEY from Credential Manager.")

    doc_p = sub.add_parser("doctor", parents=[common], help="Run environment, Chrome, MCP, and API health checks.")
    doc_p.add_argument(
        "--skip-api",
        action="store_true",
        help="Skip the live NVIDIA API ping check.",
    )
    doc_p.add_argument(
        "--skip-mcp",
        action="store_true",
        help="Skip starting enabled MCP servers during doctor.",
    )

    cfg_p = sub.add_parser("config", parents=[common], help="Inspect or update config.toml.")
    cfg_sub = cfg_p.add_subparsers(dest="config_action")
    cfg_sub.add_parser("show", help="Show active configuration (secrets redacted).")
    cfg_set = cfg_sub.add_parser("set", help="Update a configuration key.")
    cfg_set.add_argument("key", help="Configuration key name.")
    cfg_set.add_argument("value", help="New value.")

    skills_p = sub.add_parser("skills", parents=[common], help="List or inspect markdown skills.")
    skills_sub = skills_p.add_subparsers(dest="skills_action")
    skills_sub.add_parser("list", help="List available skills.")
    skills_show = skills_sub.add_parser("show", help="Print the full content of a skill.")
    skills_show.add_argument("name", help="Skill name.")

    sess_p = sub.add_parser("sessions", parents=[common], help="List, resume, search, or purge saved sessions.")
    sess_sub = sess_p.add_subparsers(dest="sessions_action")
    sess_sub.add_parser("list", help="List recent saved sessions.")
    sess_resume = sess_sub.add_parser("resume", parents=[common], help="Resume a saved session in interactive chat.")
    sess_resume.add_argument("session_id", help="Session ID or unique prefix.")
    sess_search = sess_sub.add_parser("search", help="Search saved sessions by text.")
    sess_search.add_argument("query", help="Search substring.")
    sess_delete = sess_sub.add_parser("delete", help="Delete one saved session.")
    sess_delete.add_argument("session_id", help="Session ID or unique prefix.")
    sess_purge = sess_sub.add_parser("purge", help="Delete ALL saved sessions from nemo.db.")
    sess_purge.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")

    web_p = sub.add_parser("web", parents=[common], help="Start the local Web UI on 127.0.0.1.")
    web_p.add_argument("--port", type=int, default=None, help="Port to bind on 127.0.0.1 (default 8765).")
    web_p.add_argument("--open", action="store_true", help="Open the Web UI in your browser.")
    web_p.add_argument("--no-open", action="store_true", help="Do not automatically open a browser tab.")
    web_p.add_argument("--show-token", action="store_true", help="Print the local Web UI URL & access token and exit.")

    app_p = sub.add_parser("app", parents=[common], help="Launch Pinkesh's Nemo in its own standalone desktop window.")
    app_p.add_argument("--port", type=int, default=None, help="Server port on 127.0.0.1 (default 8765).")

    ext_p = sub.add_parser("extension", parents=[common], help="Manage Chrome Side Panel extension IDs.")
    ext_sub = ext_p.add_subparsers(dest="extension_action")
    ext_sub.add_parser("list", help="List allowed Chrome extension IDs.")
    ext_allow = ext_sub.add_parser("allow", help="Allow a Chrome extension ID for Side Panel origin checks.")
    ext_allow.add_argument("extension_id", help="32-character Chrome extension ID from chrome://extensions.")
    ext_rm = ext_sub.add_parser("remove", help="Remove an allowed Chrome extension ID.")
    ext_rm.add_argument("extension_id", help="Chrome extension ID to remove.")

    tray_p = sub.add_parser("tray", parents=[common], help="Run Web UI with lightweight system tray icon and hotkey.")
    tray_p.add_argument("--hotkey", default="Ctrl+Alt+N", help="Global hotkey to open Nemo (default Ctrl+Alt+N).")

    svc_p = sub.add_parser("service", parents=[common], help="Manage auto-start Windows Task Scheduler service.")
    svc_sub = svc_p.add_subparsers(dest="service_action")
    svc_inst = svc_sub.add_parser("install", help="Install hidden logon service, global nemo shim, and Desktop shortcut.")
    svc_inst.add_argument("--no-tray", action="store_true", help="Run headless web service without tray/hotkey.")
    svc_inst.add_argument("--no-shortcut", action="store_true", help="Skip creating Desktop shortcut.")
    svc_inst.add_argument("--no-shim", action="store_true", help="Skip creating global nemo.cmd shim.")
    svc_inst.add_argument("--start", action="store_true", help="Start the scheduled task immediately.")
    svc_uninst = svc_sub.add_parser("uninstall", help="Remove Windows Task Scheduler startup task.")
    svc_uninst.add_argument("--keep-shortcut", action="store_true", help="Keep Desktop shortcut.")
    svc_sub.add_parser("status", help="Show startup service, web listener, shim, and shortcut status.")

    shim_p = sub.add_parser("shim", parents=[common], help="Install or remove global nemo.cmd PATH shim.")
    shim_sub = shim_p.add_subparsers(dest="shim_action")
    shim_inst = shim_sub.add_parser("install", help="Create nemo.cmd on user PATH.")
    shim_inst.add_argument("--bin-dir", default=None, help="Target directory for nemo.cmd.")
    shim_uninst = shim_sub.add_parser("uninstall", help="Remove nemo.cmd.")
    shim_uninst.add_argument("--bin-dir", default=None, help="Target directory containing nemo.cmd.")
    shim_sub.add_parser("status", help="Show global shim status.")

    sc_p = sub.add_parser("shortcut", parents=[common], help="Create or remove Desktop shortcut.")
    sc_sub = sc_p.add_subparsers(dest="shortcut_action")
    sc_sub.add_parser("install", help="Create Pinkesh's Nemo Desktop shortcut.")
    sc_sub.add_parser("uninstall", help="Remove Pinkesh's Nemo Desktop shortcut.")

    return parser


def _make_cli_approver(style: ConsoleStyle):
    async def approve(req: ApprovalRequest) -> bool:
        print()
        print(style.yellow(f"[approval required] {req.tool_name}"))
        print(style.dim(f"  reason: {req.reason}"))
        print(style.dim(f"  args:   {json.dumps(req.args, ensure_ascii=False)}"))
        answer = await asyncio.to_thread(input, "Allow this action? [y/N] ")
        return answer.strip().lower() == "y"

    return approve


def _make_session(
    args: argparse.Namespace,
    style: ConsoleStyle,
    resume_session_id: str | None = None,
) -> AgentSession:
    cfg: NemoConfig = load_config()
    store = SessionStore(get_db_path())
    audit = AuditLogger(get_audit_log_path())
    memory_path = get_memory_md_path()

    if resume_session_id is not None:
        loaded = store.load_session(resume_session_id)
        if loaded is None:
            raise RuntimeError(f"Session {resume_session_id!r} not found.")
        summary, _ = loaded
        if summary.mode in {"readonly", "edit"} and not hasattr(args, "mode"):
            cfg.mode = summary.mode
        if summary.model and not hasattr(args, "model"):
            cfg.model = summary.model
        if summary.allowed_roots and not hasattr(args, "dir"):
            cfg.allowed_roots = summary.allowed_roots

    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "mode", None):
        cfg.mode = args.mode
    if getattr(args, "no_thinking", False):
        cfg.enable_thinking = False
    if getattr(args, "dir", None):
        cfg.allowed_roots = [str(Path(d).expanduser().resolve()) for d in args.dir]

    api_key = get_api_key()
    if not api_key:
        raise RuntimeError(
            "Missing NVIDIA API key. Run `nemo login`, paste it in .env, or set `$env:NVIDIA_API_KEY`."
        )

    roots = cfg.resolved_roots()
    safety = SafetyPolicy(
        mode=cfg.mode,  # type: ignore[arg-type]
        allowed_roots=roots,
        allowed_hosts=cfg.allowed_hosts,
        approve_fn=_make_cli_approver(style),
        approval_policy=cfg.approval_policy,  # type: ignore[arg-type]
    )

    skill_registry = SkillRegistry(get_skills_dirs(cfg))
    tools = build_builtin_tools(
        safety=safety,
        max_tool_chars=cfg.max_tool_chars,
        command_timeout=cfg.command_timeout,
    )
    load_skill_spec = build_load_skill_tool(skill_registry)
    tools[load_skill_spec.name] = load_skill_spec

    mcp_path = get_mcp_config_path(cfg)
    mcp_manager = MCPManager(cfg, mcp_config_path=mcp_path)

    limiter = get_shared_limiter(max_rpm=cfg.rpm_limit, min_gap=cfg.min_request_gap)
    llm = NemotronClient(cfg, api_key=api_key, rate_limiter=limiter)
    return AgentSession(
        config=cfg,
        llm=llm,
        safety=safety,
        tools=tools,
        model=cfg.model,
        enable_thinking=cfg.enable_thinking,
        skill_registry=skill_registry,
        mcp_manager=mcp_manager,
        session_id=resume_session_id,
        session_store=store,
        audit_logger=audit,
        memory_path=memory_path,
    )


def _make_callbacks(style: ConsoleStyle, show_thinking: bool) -> AgentCallbacks:
    state = {"in_reasoning": False, "had_content": False}

    def on_step(step: int, max_steps: int) -> None:
        if state["in_reasoning"]:
            print("\033[0m" if style.use_color else "", flush=True)
            state["in_reasoning"] = False
        state["had_content"] = False
        print(style.dim(f"[step {step}/{max_steps}]"), flush=True)

    def on_reasoning(delta: str) -> None:
        if not show_thinking:
            return
        if not state["in_reasoning"]:
            if style.use_color:
                print("\033[2m", end="", flush=True)
            else:
                print("[thinking] ", end="", flush=True)
            state["in_reasoning"] = True
        print(delta, end="", flush=True)

    def on_content(delta: str) -> None:
        if state["in_reasoning"]:
            if style.use_color:
                print("\033[0m", end="")
            print()
            state["in_reasoning"] = False
        state["had_content"] = True
        print(delta, end="", flush=True)

    def on_tool_start(name: str, args: dict[str, Any]) -> None:
        if state["in_reasoning"]:
            if style.use_color:
                print("\033[0m", end="")
            print()
            state["in_reasoning"] = False
        if state["had_content"]:
            print()
            state["had_content"] = False
        print(style.cyan(f"[tool] {name} {format_tool_preview(args)}"), flush=True)

    def on_tool_end(name: str, result: str) -> None:
        preview = result.splitlines()[0][:100] if result else ""
        if result.startswith(("Error", "Blocked", "User denied")):
            print(style.red(f"[tool result] {name} -> {result[:300]}"), flush=True)
        else:
            print(style.dim(f"[tool result] {name} -> {len(result)} chars ({preview})"), flush=True)

    def on_rate_limit(seconds_left: int, attempt: int) -> None:
        print(
            style.yellow(f"\r[rate limited (attempt {attempt}), retrying in {seconds_left}s] "),
            end="",
            flush=True,
        )
        if seconds_left <= 1:
            print()

    def on_status(msg: str) -> None:
        print(style.yellow(msg), flush=True)

    return AgentCallbacks(
        on_step=on_step,
        on_reasoning=on_reasoning,
        on_content=on_content,
        on_tool_start=on_tool_start,
        on_tool_end=on_tool_end,
        on_rate_limit=on_rate_limit,
        on_status=on_status,
    )


async def _run_interactive(
    session: AgentSession, style: ConsoleStyle, resumed: bool = False
) -> int:
    roots_str = ", ".join(str(r) for r in session.safety.allowed_roots)
    print(style.bold(f"Nemo v{__version__}"))
    print(style.dim(f"Session: {session.session_id}" + (" (resumed)" if resumed else "")))
    print(style.dim(f"Model:   {session.model}"))
    print(style.dim(f"Mode:    {session.safety.mode}"))
    print(style.dim(f"Roots:   {roots_str}"))
    if session.mcp_manager and session.mcp_manager.enabled_servers:
        names = ", ".join(s.name for s in session.mcp_manager.enabled_servers)
        print(style.dim(f"MCP:     {names} (starts lazily on first message)"))
    print(
        style.dim(
            "Commands: /mode readonly|edit, /remember <text>, /memory, /skills, /clear, /help, exit\n"
        )
    )
    if resumed and len(session.messages) > 1:
        recent = [
            m for m in session.messages[1:] if m.get("role") in {"user", "assistant"}
        ][-4:]
        if recent:
            print(style.dim("--- Recent messages ---"))
            for m in recent:
                snippet = str(m.get("content") or "").strip().replace("\n", " ")[:120]
                if snippet:
                    print(style.dim(f"  {m['role']}: {snippet}"))
            print(style.dim("-----------------------\n"))

    try:
        while True:
            try:
                prompt = (await asyncio.to_thread(input, "You: ")).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0

            if not prompt:
                continue
            if prompt.lower() in {"exit", "quit"}:
                return 0
            if prompt == "/help":
                print(
                    "Commands:\n"
                    "  /mode readonly|edit  Switch permission mode\n"
                    "  /remember <text>     Append a note to memory.md\n"
                    "  /memory              Show memory.md contents\n"
                    "  /skills              List loaded skills\n"
                    "  /clear               Reset conversation history\n"
                    "  exit | quit          Exit Nemo\n"
                )
                continue
            if prompt.startswith("/remember"):
                note = prompt[len("/remember") :].strip()
                if not note:
                    print(style.red("Usage: /remember <text>\n"))
                    continue
                mem_file = session.remember(note)
                print(style.green(f"Saved to {mem_file}.\n"))
                continue
            if prompt == "/memory":
                mem_text = load_memory_text(session.memory_path)
                print((mem_text or "(memory.md is empty)") + "\n")
                continue
            if prompt == "/skills":
                if session.skill_registry:
                    print(session.skill_registry.render_index() + "\n")
                else:
                    print("No skill registry loaded.\n")
                continue
            if prompt == "/clear":
                session.reset_history()
                print(style.dim("Conversation cleared.\n"))
                continue
            if prompt.startswith("/mode"):
                parts = prompt.split()
                if len(parts) == 2 and parts[1] in {"readonly", "edit"}:
                    session.set_mode(parts[1])  # type: ignore[arg-type]
                    print(style.green(f"Mode switched to {parts[1]}.\n"))
                else:
                    print(style.red("Usage: /mode readonly | /mode edit\n"))
                continue

            callbacks = _make_callbacks(style, session.enable_thinking)
            cancel_event = asyncio.Event()
            loop = asyncio.get_running_loop()
            turn_task = asyncio.create_task(
                session.run_turn(prompt, callbacks=callbacks, cancel_event=cancel_event)
            )
            prev_sigint = signal.getsignal(signal.SIGINT)

            def _handle_sigint(_signum: int, _frame: Any) -> None:
                cancel_event.set()
                loop.call_soon_threadsafe(turn_task.cancel)

            signal.signal(signal.SIGINT, _handle_sigint)
            try:
                result = await turn_task
                print()
                if result.stopped_reason == "max_steps":
                    print(style.yellow(f"[stopped after max {session.config.max_steps} steps]"))
                elif result.stopped_reason == "max_runtime":
                    print(style.yellow("[stopped after reaching max runtime]"))
                elif result.stopped_reason == "cancelled":
                    print(style.yellow("[turn cancelled]"))
            except (KeyboardInterrupt, asyncio.CancelledError):
                if not turn_task.done():
                    turn_task.cancel()
                    try:
                        await turn_task
                    except asyncio.CancelledError:
                        pass
                print(style.yellow("\n[turn cancelled]\n"))
            except Exception as exc:
                print(style.red(f"\nError: {exc}\n"))
            finally:
                signal.signal(signal.SIGINT, prev_sigint)
    finally:
        if session.mcp_manager is not None:
            await session.mcp_manager.close()


async def _run_oneshot(session: AgentSession, task: str, style: ConsoleStyle) -> int:
    callbacks = _make_callbacks(style, session.enable_thinking)
    try:
        result = await session.run_turn(task, callbacks=callbacks)
        print()
        if result.stopped_reason != "completed":
            print(style.yellow(f"[stopped: {result.stopped_reason}]"))
            return 1
        return 0
    except KeyboardInterrupt:
        print(style.yellow("\n[cancelled]"))
        return 1
    except Exception as exc:
        print(style.red(f"\nError: {exc}"))
        return 1
    finally:
        if session.mcp_manager is not None:
            await session.mcp_manager.close()


def _cmd_login(style: ConsoleStyle) -> int:
    try:
        key = getpass("Enter NVIDIA_API_KEY (input hidden): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1
    if not key:
        print(style.red("Error: API key cannot be empty."))
        return 1
    save_api_key(key)
    print(style.green("NVIDIA API key saved to Windows Credential Manager."))
    return 0


def _cmd_logout(style: ConsoleStyle) -> int:
    if delete_api_key():
        print(style.green("Removed NVIDIA API key from Windows Credential Manager."))
    else:
        print(style.dim("No stored NVIDIA API key found in Windows Credential Manager."))
    return 0


async def _cmd_doctor(
    style: ConsoleStyle, skip_api: bool, skip_mcp: bool
) -> int:
    checks = await run_doctor(check_api=not skip_api, check_mcp=not skip_mcp)
    all_passed = True
    for chk in checks:
        if chk.warning:
            tag = style.yellow("WARN")
        elif chk.passed:
            tag = style.green("PASS")
        else:
            tag = style.red("FAIL")
        print(f"[{tag}] {chk.name}: {chk.detail}")
        if not chk.passed:
            all_passed = False
        if (not chk.passed or chk.warning) and chk.fix:
            print(style.yellow(f"       Fix: {chk.fix}"))
    return 0 if all_passed else 1


def _cmd_config(args: argparse.Namespace, style: ConsoleStyle) -> int:
    action = getattr(args, "config_action", None) or "show"
    if action == "show":
        cfg = load_config()
        print(f"Config path: {get_config_path()}")
        print(json.dumps(cfg.to_safe_dict(), indent=2))
        return 0
    if action == "set":
        try:
            cfg = set_config_value(args.key, args.value)
        except Exception as exc:
            print(style.red(f"Error: {exc}"))
            return 1
        print(style.green(f"Updated {args.key} in {get_config_path()}"))
        print(json.dumps(cfg.to_safe_dict(), indent=2))
        return 0
    return 1


def _cmd_skills(args: argparse.Namespace, style: ConsoleStyle) -> int:
    cfg = load_config()
    registry = SkillRegistry(get_skills_dirs(cfg))
    action = getattr(args, "skills_action", None) or "list"
    if action == "list":
        skills = registry.list_skills()
        if not skills:
            print("No skills found.")
            return 0
        for skill in skills:
            print(f"{style.cyan(skill.name)}: {skill.description}")
            print(style.dim(f"  file: {skill.path}"))
        return 0
    if action == "show":
        entry = registry.get_skill(args.name)
        if entry is None:
            print(style.red(f"Error: skill {args.name!r} not found."))
            return 1
        print(entry.body)
        return 0
    return 1


def _cmd_sessions(args: argparse.Namespace, style: ConsoleStyle) -> int:
    store = SessionStore(get_db_path())
    action = getattr(args, "sessions_action", None) or "list"
    if action == "list":
        rows = store.list_sessions()
        if not rows:
            print("No saved sessions.")
            return 0
        for s in rows:
            print(f"{style.cyan(s.id)}  [{s.mode}]  ({s.message_count} msgs)  {s.title}")
            print(style.dim(f"  updated: {s.updated_at}  model: {s.model}"))
        return 0
    if action == "search":
        rows = store.search_sessions(args.query)
        if not rows:
            print(f"No sessions matching {args.query!r}.")
            return 0
        for s in rows:
            print(f"{style.cyan(s.id)}  [{s.mode}]  {s.title}")
        return 0
    if action == "delete":
        try:
            deleted = store.delete_session(args.session_id)
        except Exception as exc:
            print(style.red(f"Error: {exc}"))
            return 1
        if deleted:
            print(style.green(f"Deleted session {args.session_id}."))
            return 0
        print(style.red(f"Session {args.session_id!r} not found."))
        return 1
    if action == "purge":
        if not getattr(args, "yes", False):
            ans = input("Delete ALL saved sessions from nemo.db? [y/N] ").strip().lower()
            if ans != "y":
                print("Cancelled.")
                return 0
        count = store.purge_sessions()
        print(style.green(f"Purged {count} session(s) from {store.db_path}."))
        return 0
    if action == "resume":
        try:
            session = _make_session(args, style, resume_session_id=args.session_id)
        except Exception as exc:
            print(style.red(f"Error: {exc}"))
            return 1
        return asyncio.run(_run_interactive(session, style, resumed=True))
    return 1


def _cmd_web(args: argparse.Namespace, style: ConsoleStyle) -> int:
    import uvicorn
    from nemo.service import is_port_listening
    from nemo.web.server import create_app, ensure_web_token

    cfg, token = ensure_web_token()
    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "mode", None):
        cfg.mode = args.mode
    if getattr(args, "no_thinking", False):
        cfg.enable_thinking = False
    if getattr(args, "dir", None):
        cfg.allowed_roots = [str(Path(d).expanduser().resolve()) for d in args.dir]
    if getattr(args, "port", None):
        cfg.web_port = int(args.port)

    # Strictly bind to 127.0.0.1 only.
    host = "127.0.0.1"
    port = cfg.web_port
    url = f"http://{host}:{port}/?token={token}"
    if getattr(args, "show_token", False):
        print(f"URL:   {url}")
        print(f"Token: {token}")
        return 0
    should_open = bool(getattr(args, "open", False)) or not bool(getattr(args, "no_open", False))

    if is_port_listening(host, port):
        print(style.green(f"Nemo Web UI is already running at {url}"), flush=True)
        if should_open:
            webbrowser.open(url)
        return 0

    print(style.bold(f"Nemo Web UI v{__version__}"), flush=True)
    print(style.green(f"Open: {url}"), flush=True)
    print(style.dim(f"Roots: {', '.join(str(r) for r in cfg.resolved_roots())}"), flush=True)
    if not get_api_key():
        print(
            style.yellow("Warning: NVIDIA_API_KEY is not set yet. Set it via `nemo login` or .env."),
            flush=True,
        )

    if should_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    app = create_app(config=cfg)
    uvicorn.run(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        timeout_keep_alive=30,
        ws_ping_interval=30.0,
        ws_ping_timeout=90.0,
        limit_concurrency=20,
    )
    return 0


def _cmd_app(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.desktop_app import launch_desktop_app
    from nemo.web.server import ensure_web_token

    cfg, _ = ensure_web_token()
    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "mode", None):
        cfg.mode = args.mode
    if getattr(args, "no_thinking", False):
        cfg.enable_thinking = False
    if getattr(args, "dir", None):
        cfg.allowed_roots = [str(Path(d).expanduser().resolve()) for d in args.dir]
    if getattr(args, "port", None):
        cfg.web_port = int(args.port)
    try:
        return launch_desktop_app(config=cfg)
    except Exception as exc:
        print(style.red(f"Error: {exc}"))
        return 1


def _cmd_tray(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.tray import run_tray
    from nemo.web.server import ensure_web_token

    cfg, _ = ensure_web_token()
    if getattr(args, "model", None):
        cfg.model = args.model
    if getattr(args, "mode", None):
        cfg.mode = args.mode
    if getattr(args, "no_thinking", False):
        cfg.enable_thinking = False
    if getattr(args, "dir", None):
        cfg.allowed_roots = [str(Path(d).expanduser().resolve()) for d in args.dir]
    hotkey = str(getattr(args, "hotkey", "Ctrl+Alt+N"))
    try:
        return run_tray(config=cfg, hotkey=hotkey)
    except Exception as exc:
        print(style.red(f"Error: {exc}"))
        return 1


def _cmd_service(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.service import (
        get_service_status,
        install_desktop_shortcut,
        install_service,
        install_shim,
        start_service_now,
        uninstall_desktop_shortcut,
        uninstall_service,
    )

    action = getattr(args, "service_action", None) or "status"
    cfg = load_config()
    if action == "status":
        st = get_service_status(port=cfg.web_port)
        print(f"Task Scheduler ({'NemoWebService'}): {st.task_state}")
        print(f"Web UI (127.0.0.1:{cfg.web_port}): {'listening' if st.web_listening else 'not running'}")
        print(f"Global shim: {st.shim_path or 'not installed'}")
        print(f"Desktop shortcut: {st.shortcut_path or 'not installed'}")
        return 0
    if action == "install":
        try:
            use_tray = not bool(getattr(args, "no_tray", False))
            install_service(use_tray=use_tray)
            print(style.green("Registered hidden Task Scheduler startup task 'NemoWebService'."))
            if not getattr(args, "no_shim", False):
                shim_path, path_updated = install_shim()
                msg = f"Global shim installed at {shim_path}"
                if path_updated:
                    msg += " (added folder to User PATH; open a new terminal to use `nemo`)"
                print(style.green(msg))
            if not getattr(args, "no_shortcut", False):
                sc_path = install_desktop_shortcut()
                print(style.green(f"Desktop shortcut created at {sc_path}"))
            if getattr(args, "start", False):
                start_service_now()
                print(style.green("Started NemoWebService."))
            return 0
        except Exception as exc:
            print(style.red(f"Error: {exc}"))
            return 1
    if action == "uninstall":
        removed = uninstall_service()
        if removed:
            print(style.green("Removed Task Scheduler task 'NemoWebService'."))
        else:
            print(style.dim("Task Scheduler task 'NemoWebService' was not installed."))
        if not getattr(args, "keep_shortcut", False):
            if uninstall_desktop_shortcut():
                print(style.green("Removed Desktop shortcut."))
        return 0
    return 1


def _cmd_shim(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.service import find_installed_shim, install_shim, uninstall_shim

    action = getattr(args, "shim_action", None) or "status"
    bin_dir = Path(args.bin_dir).expanduser() if getattr(args, "bin_dir", None) else None
    if action == "status":
        found = find_installed_shim()
        print(f"Global shim: {found or 'not installed'}")
        return 0
    if action == "install":
        shim_path, updated = install_shim(bin_dir)
        print(style.green(f"Installed shim: {shim_path}"))
        if updated:
            print(style.yellow("Added directory to User PATH. Open a new terminal and run `nemo --version`."))
        return 0
    if action == "uninstall":
        if uninstall_shim(bin_dir):
            print(style.green("Removed nemo.cmd shim."))
        else:
            print(style.dim("No nemo.cmd shim found."))
        return 0
    return 1


def _cmd_shortcut(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.service import install_desktop_shortcut, uninstall_desktop_shortcut

    action = getattr(args, "shortcut_action", None) or "install"
    if action == "install":
        try:
            path = install_desktop_shortcut()
            print(style.green(f"Created Desktop shortcut: {path}"))
            return 0
        except Exception as exc:
            print(style.red(f"Error: {exc}"))
            return 1
    if action == "uninstall":
        if uninstall_desktop_shortcut():
            print(style.green("Removed Desktop shortcut."))
        else:
            print(style.dim("Desktop shortcut not found."))
        return 0
    return 1


def _cmd_extension(args: argparse.Namespace, style: ConsoleStyle) -> int:
    from nemo.config import save_config

    cfg = load_config()
    action = getattr(args, "extension_action", None) or "list"
    if action == "list":
        if not cfg.allowed_extension_ids:
            print("No allowed Chrome extension IDs configured.")
            print(style.dim(f"Extension folder: {Path(__file__).resolve().parents[2] / 'chrome-extension'}"))
            return 0
        for eid in cfg.allowed_extension_ids:
            print(eid)
        return 0
    if action == "allow":
        eid = str(args.extension_id).strip().lower()
        if not eid:
            print(style.red("Error: extension ID cannot be empty."))
            return 1
        if eid not in cfg.allowed_extension_ids:
            cfg.allowed_extension_ids.append(eid)
            save_config(cfg)
        print(style.green(f"Allowed Chrome extension ID: {eid}"))
        return 0
    if action == "remove":
        eid = str(args.extension_id).strip().lower()
        before = len(cfg.allowed_extension_ids)
        cfg.allowed_extension_ids = [x for x in cfg.allowed_extension_ids if x != eid]
        if len(cfg.allowed_extension_ids) == before:
            print(style.dim(f"Extension ID {eid} was not in allowed_extension_ids."))
            return 0
        save_config(cfg)
        print(style.green(f"Removed Chrome extension ID: {eid}"))
        return 0
    return 1


def main(argv: list[str] | None = None) -> int:
    """Entry point for the `nemo` CLI."""
    _configure_utf8_streams()
    parser = _build_parser()
    args = parser.parse_args(argv)
    style = ConsoleStyle(use_color=not getattr(args, "no_color", False))

    cmd = getattr(args, "command", None)
    if cmd == "login":
        return _cmd_login(style)
    if cmd == "logout":
        return _cmd_logout(style)
    if cmd == "config":
        return _cmd_config(args, style)
    if cmd == "skills":
        return _cmd_skills(args, style)
    if cmd == "sessions":
        return _cmd_sessions(args, style)
    if cmd == "web":
        return _cmd_web(args, style)
    if cmd == "app":
        return _cmd_app(args, style)
    if cmd == "extension":
        return _cmd_extension(args, style)
    if cmd == "tray":
        return _cmd_tray(args, style)
    if cmd == "service":
        return _cmd_service(args, style)
    if cmd == "shim":
        return _cmd_shim(args, style)
    if cmd == "shortcut":
        return _cmd_shortcut(args, style)
    if cmd == "doctor":
        return asyncio.run(
            _cmd_doctor(
                style,
                skip_api=bool(getattr(args, "skip_api", False)),
                skip_mcp=bool(getattr(args, "skip_mcp", False)),
            )
        )

    try:
        session = _make_session(args, style)
    except Exception as exc:
        print(style.red(f"Error: {exc}"))
        return 1

    if cmd == "run":
        return asyncio.run(_run_oneshot(session, args.task, style))
    return asyncio.run(_run_interactive(session, style))


if __name__ == "__main__":
    raise SystemExit(main())
