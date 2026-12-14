"""Tests for MCP 1.x/2.x compat, readonly write-tool filtering, skills, and Chrome doctor."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nemo.agent import AgentSession, build_system_prompt
from nemo.config import NemoConfig, get_repo_root
from nemo.doctor import PLAYWRIGHT_EXTENSION_ID, run_doctor, scan_chrome_profiles
from nemo.llm import NemotronClient
from nemo.mcp_manager import (
    MCPManager,
    MCPServerConfig,
    build_server_env,
    build_spawn_command,
    extract_result_text,
    get_mcp_server_class,
    get_tool_input_schema,
    is_result_error,
)
from nemo.ratelimit import SharedRateLimiter
from nemo.safety import SafetyPolicy, check_mysql_query_safety
from nemo.skills import SkillRegistry, build_load_skill_tool


class FakeMCP1xSession:
    """Mimics mcp 1.x naming: inputSchema, isError."""

    async def initialize(self) -> None:
        return None

    async def list_tools(self) -> Any:
        return SimpleNamespace(
            tools=[
                SimpleNamespace(
                    name="fetch_row",
                    description="Read a row",
                    inputSchema={"type": "object", "properties": {"id": {"type": "integer"}}},
                    annotations=SimpleNamespace(readOnlyHint=True),
                ),
                SimpleNamespace(
                    name="delete_row",
                    description="Delete a row",
                    inputSchema={"type": "object", "properties": {"id": {"type": "integer"}}},
                    annotations=SimpleNamespace(readOnlyHint=False),
                ),
            ]
        )

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "fetch_row":
            return SimpleNamespace(
                isError=False,
                content=[SimpleNamespace(type="text", text=f"row:{args.get('id')}")],
            )
        return SimpleNamespace(
            isError=True,
            content=[SimpleNamespace(type="text", text="delete failed")],
        )


class FakeMCP2xSession:
    """Mimics mcp 2.x naming: input_schema, is_error."""

    async def initialize(self) -> None:
        return None

    async def list_tools(self) -> Any:
        return SimpleNamespace(
            tools=[
                SimpleNamespace(
                    name="read_items",
                    description="Read items",
                    input_schema={"type": "object", "properties": {}},
                ),
                SimpleNamespace(
                    name="write_item",
                    description="Write an item",
                    input_schema={"type": "object", "properties": {"val": {"type": "string"}}},
                ),
            ]
        )

    async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        return SimpleNamespace(
            is_error=False,
            content=[SimpleNamespace(type="text", text=f"{name}:{args}")],
        )


def test_mcp_sdk_1x_and_2x_compat_helpers() -> None:
    t1 = SimpleNamespace(inputSchema={"type": "object", "properties": {"a": {"type": "string"}}})
    t2 = SimpleNamespace(input_schema={"type": "object", "properties": {"b": {"type": "integer"}}})
    assert "a" in get_tool_input_schema(t1)["properties"]
    assert "b" in get_tool_input_schema(t2)["properties"]

    r1 = SimpleNamespace(isError=True, content=[SimpleNamespace(type="text", text="boom1")])
    r2 = SimpleNamespace(is_error=True, content=[SimpleNamespace(type="text", text="boom2")])
    assert is_result_error(r1) is True
    assert is_result_error(r2) is True
    assert extract_result_text(r1) == "Error: boom1"
    assert extract_result_text(r2) == "Error: boom2"

    # Real installed SDK server class (MCPServer in 2.x or FastMCP in 1.x) loads cleanly.
    srv_cls = get_mcp_server_class()
    srv = srv_cls("nemo-test")
    assert srv is not None


def test_mcp_readonly_excludes_write_tool_for_both_sdk_shapes(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = NemoConfig(allowed_roots=[str(tmp_path)], mode="readonly")
        srv1 = MCPServerConfig(name="srv1", command="fake", mode="read")
        srv2 = MCPServerConfig(
            name="srv2",
            command="fake",
            mode="read",
            write_tools=["write_item"],
        )
        manager = MCPManager(cfg, servers={"srv1": srv1, "srv2": srv2})
        await manager.start_server(srv1, session_override=FakeMCP1xSession())  # type: ignore[arg-type]
        await manager.start_server(srv2, session_override=FakeMCP2xSession())  # type: ignore[arg-type]

        safety = SafetyPolicy(mode="readonly", allowed_roots=[tmp_path])
        llm = NemotronClient(
            cfg,
            api_key="test",
            rate_limiter=SharedRateLimiter(min_gap=0.0),
            client=SimpleNamespace(),  # type: ignore[arg-type]
        )
        session = AgentSession(
            config=cfg, llm=llm, safety=safety, tools=manager.get_tools()
        )

        exposed_readonly = {
            t["function"]["name"] for t in session.visible_tool_schemas()
        }
        assert "srv1__fetch_row" in exposed_readonly
        assert "srv2__read_items" in exposed_readonly
        assert "srv1__delete_row" not in exposed_readonly
        assert "srv2__write_item" not in exposed_readonly

        # Calling read tool works across 1.x/2.x shapes
        res = await manager.get_tools()["srv1__fetch_row"].handler({"id": 42})
        assert res == "row:42"

        # Switching to edit mode exposes write tools
        session.set_mode("edit")
        exposed_edit = {t["function"]["name"] for t in session.visible_tool_schemas()}
        assert "srv1__delete_row" in exposed_edit
        assert "srv2__write_item" in exposed_edit

    asyncio.run(_run())


def test_playwright_spawn_command_and_env_isolation(monkeypatch) -> None:
    monkeypatch.setenv("NVIDIA_API_KEY", "nvapi-secret-must-not-leak")
    monkeypatch.setenv("PLAYWRIGHT_MCP_EXTENSION_TOKEN", "pw-tok-123")

    cfg = NemoConfig(chrome_profile="Profile 2")
    srv = MCPServerConfig(
        name="playwright",
        command="npx",
        args=["-y", "@playwright/mcp@latest", "--extension"],
    )
    cmd, args = build_spawn_command(srv, cfg)
    assert cmd == "cmd"
    assert args[:4] == ["/c", "npx", "-y", "@playwright/mcp@latest"]
    assert "--extension" in args
    assert "--profile-dir-name=Profile 2" in args

    env = build_server_env(srv)
    assert "NVIDIA_API_KEY" not in env
    assert env["PLAYWRIGHT_MCP_EXTENSION_TOKEN"] == "pw-tok-123"


def test_skills_index_hot_reload_and_clappia_skill(tmp_path: Path) -> None:
    # Existing Clappia skill (without frontmatter) loads properly
    real_skills = SkillRegistry([get_repo_root() / "skills"])
    clappia = real_skills.get_skill("clappia-workflow-log-audit")
    assert clappia is not None
    assert "READ-ONLY" in clappia.body

    # Hot reload when a new skill is added or edited
    reg = SkillRegistry([tmp_path])
    assert reg.render_index() == "(no skills loaded)"

    skill_file = tmp_path / "sample.md"
    skill_file.write_text(
        "---\nname: sample-skill\ndescription: First version\n---\n\nStep 1\n",
        encoding="utf-8",
    )
    assert "sample-skill: First version" in reg.render_index()

    tool = build_load_skill_tool(reg)
    loaded = asyncio.run(tool.handler({"name": "sample-skill"}))
    assert loaded == "Step 1"

    # Modify file and verify hot-reload updates index & content
    import os

    skill_file.write_text(
        "---\nname: sample-skill\ndescription: Updated version\n---\n\nStep 2\n",
        encoding="utf-8",
    )
    stat = skill_file.stat()
    os.utime(skill_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert "sample-skill: Updated version" in reg.render_index()
    assert asyncio.run(tool.handler({"name": "sample-skill"})) == "Step 2"


def test_doctor_detects_chrome_profiles_and_extension_token(tmp_path: Path, monkeypatch) -> None:
    user_data = tmp_path / "User Data"
    (user_data / "Default").mkdir(parents=True)
    p2 = user_data / "Profile 2"
    (p2 / "Extensions" / PLAYWRIGHT_EXTENSION_ID).mkdir(parents=True)

    profiles, with_ext = scan_chrome_profiles(user_data)
    assert profiles == ["Default", "Profile 2"]
    assert with_ext == ["Profile 2"]

    monkeypatch.setenv("PLAYWRIGHT_MCP_EXTENSION_TOKEN", "wrong-token")
    monkeypatch.setenv("NEMO_CONFIG_PATH", str(tmp_path / "missing.toml"))
    monkeypatch.setenv("NEMO_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)

    checks = asyncio.run(
        run_doctor(
            check_api=False,
            check_mcp=False,
            chrome_user_data_dir=user_data,
        )
    )
    by_name = {c.name: c for c in checks}
    assert by_name["Chrome & Playwright extension"].passed is True
    assert "Profile 2" in by_name["Chrome & Playwright extension"].detail
    assert by_name["PLAYWRIGHT_MCP_EXTENSION_TOKEN"].warning is True


def test_agent_only_starts_playwright_on_browser_intent() -> None:
    assert AgentSession._needs_browser("List files in this folder") is False
    assert AgentSession._needs_browser("Read sample.txt") is False
    assert AgentSession._needs_browser("open https://app.vezapp.com/app/FMT804938/logs") is True
    assert AgentSession._needs_browser("Check Clappia workflow errors") is True


def test_mysql_safety_and_multidb_isolation_prompt(tmp_path: Path) -> None:
    assert check_mysql_query_safety("mysql__mysql_query", {"sql": "SHOW DATABASES;"}, "readonly") is None
    assert (
        check_mysql_query_safety(
            "mysql__mysql_query",
            {"sql": "SELECT id, name FROM abt.customers WHERE note = 'delete; drop' LIMIT 10;"},
            "readonly",
        )
        is None
    )
    assert check_mysql_query_safety(
        "mysql__mysql_query", {"sql": "DELETE FROM abt.customers WHERE id = 1"}, "readonly"
    ) is not None
    assert check_mysql_query_safety(
        "mysql__mysql_query", {"sql": "SELECT * FROM mysql.user"}, "edit"
    ) is not None
    assert check_mysql_query_safety(
        "mysql__mysql_query", {"sql": "SELECT 1; SELECT 2"}, "readonly"
    ) is not None

    safety = SafetyPolicy(mode="readonly", allowed_roots=[tmp_path])
    prompt_no_mysql = build_system_prompt(safety, has_mysql_tools=False)
    assert "MySQL Multi-DB Isolation Rules" not in prompt_no_mysql

    prompt_with_mysql = build_system_prompt(safety, has_mysql_tools=True)
    assert "MySQL Multi-DB Isolation" in prompt_with_mysql
    assert "mysql_search_schema" in prompt_with_mysql
    assert "ABT" in prompt_with_mysql


def test_mcp_manager_auto_reconnects_on_closed_session(tmp_path: Path, monkeypatch) -> None:
    from nemo.mcp_manager import McpError

    class DeadSession:
        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            try:
                raise McpError(-32000, "Connection closed")
            except TypeError:
                raise McpError(SimpleNamespace(code=-32000, message="Connection closed", data=None))  # type: ignore[arg-type]

    class LiveSession:
        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            return SimpleNamespace(
                isError=False,
                content=[SimpleNamespace(type="text", text="reconnected-ok")],
            )

    cfg = NemoConfig(allowed_roots=[str(tmp_path)])
    srv = MCPServerConfig(name="mysql", command="npx", args=[], enabled=True, mode="read")
    mgr = MCPManager(cfg, servers={"mysql": srv})
    mgr._sessions["mysql"] = DeadSession()  # type: ignore[assignment]

    restarts = 0

    async def fake_start(server: MCPServerConfig, **kwargs: Any):
        nonlocal restarts
        restarts += 1
        mgr._sessions["mysql"] = LiveSession()  # type: ignore[assignment]
        return []

    monkeypatch.setattr(mgr, "start_server", fake_start)

    out = asyncio.run(mgr.call_server_tool("mysql", "mysql_query", {"sql": "SHOW DATABASES;"}))
    assert restarts == 1
    assert out == "reconnected-ok"


def test_db_catalog_learns_persists_and_searches_columns(tmp_path: Path) -> None:
    import json
    from nemo.db_catalog import build_db_catalog_tools

    sql_calls: list[str] = []

    class FakeMySQLSession:
        async def call_tool(self, name: str, args: dict[str, Any]) -> Any:
            sql = str(args.get("sql", ""))
            sql_calls.append(sql)
            if "SHOW DATABASES" in sql:
                payload = [{"Database": "ABT"}, {"Database": "Chemtrol"}, {"Database": "mysql"}]
            elif "information_schema.tables" in sql:
                payload = [
                    {"table_name": "Cust_Mast", "table_type": "BASE TABLE", "table_rows": 120},
                    {"table_name": "stock_abt", "table_type": "BASE TABLE", "table_rows": 332},
                    {"table_name": "vw_BinStockSummary", "table_type": "VIEW", "table_rows": None},
                ]
            else:
                payload = [
                    {"table_name": "Cust_Mast", "column_name": "CustName", "data_type": "varchar", "column_key": ""},
                    {"table_name": "stock_abt", "column_name": "PartCode", "data_type": "varchar", "column_key": "PRI"},
                    {"table_name": "stock_abt", "column_name": "ClosingQty", "data_type": "decimal", "column_key": ""},
                    {"table_name": "vw_BinStockSummary", "column_name": "BinQty", "data_type": "decimal", "column_key": ""},
                ]
            return SimpleNamespace(
                isError=False,
                content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            )

    cfg = NemoConfig(allowed_roots=[str(tmp_path)])
    srv = MCPServerConfig(name="mysql", command="npx", args=[], enabled=True, mode="read")
    mgr = MCPManager(cfg, servers={"mysql": srv})
    mgr._sessions["mysql"] = FakeMySQLSession()  # type: ignore[assignment]

    cat_dir = tmp_path / "db_catalog"
    tools = build_db_catalog_tools(mgr, catalog_dir=cat_dir)

    # First search auto-indexes ABT schema and saves ABT.json (never touches Chemtrol)
    res1 = asyncio.run(
        tools["mysql_search_schema"].handler({"database": "abt", "query": "stock qty"})
    )
    assert "ABT.stock_abt" in res1
    assert "ClosingQty (decimal)" in res1
    assert "ABT.vw_BinStockSummary" in res1
    assert "Chemtrol" not in res1
    assert (cat_dir / "ABT.json").is_file()
    calls_after_first = len(sql_calls)

    # Second search reads cached ABT.json without running information_schema queries again
    res2 = asyncio.run(
        tools["mysql_search_schema"].handler({"database": "ABT", "query": "CustName"})
    )
    assert "ABT.Cust_Mast" in res2
    assert len(sql_calls) == calls_after_first + 1  # only SHOW DATABASES resolution ran
