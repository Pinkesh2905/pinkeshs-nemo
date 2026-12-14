"""Persistent per-database MySQL schema catalog and semantic table/column search."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from typing import Any

from nemo.config import get_data_dir
from nemo.mcp_manager import MCPManager
from nemo.tools.builtin import ToolSpec

_IST = timezone(timedelta(hours=5, minutes=30))
_SYSTEM_SCHEMAS = frozenset({"information_schema", "mysql", "performance_schema", "sys"})
_SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_$-]+$")

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "stock": ("stock", "store", "bin", "inv", "inventory", "item", "ledger", "qty", "closing", "opening", "bal"),
    "inventory": ("stock", "store", "bin", "inv", "item", "ledger", "qty"),
    "store": ("store", "stock", "bin", "item", "grn", "issue"),
    "customer": ("cust", "customer", "client", "party", "buyer", "dispatch"),
    "supplier": ("sup", "supplier", "vendor", "po", "grn"),
    "vendor": ("vendor", "sup", "supplier", "po", "grn", "dc"),
    "order": ("po", "order", "schedule", "dispatch", "challan"),
    "purchase": ("po", "purchase", "grn", "sup", "vendor"),
    "dispatch": ("dispatch", "disp", "truck", "load", "loading", "challan", "adherence"),
    "production": ("prod", "melt", "mould", "mou", "core", "pouring", "cnc", "fettling", "heat"),
    "quality": ("test", "uts", "hardness", "spectrometer", "sand", "micro", "rej", "rejection", "calib"),
    "rejection": ("rej", "rejection", "scrap", "bd", "alarm"),
    "employee": ("emp", "oper", "operator", "user", "staff"),
}


def get_db_catalog_dir(catalog_dir: Path | None = None) -> Path:
    """Return directory storing persistent per-database schema catalogs."""
    return catalog_dir or (get_data_dir() / "db_catalog")


def _parse_mysql_json(raw: str) -> list[dict[str, Any]]:
    text = str(raw or "").strip()
    if text.startswith("Error:"):
        raise RuntimeError(text)
    if "Query execution time:" in text:
        text = text.rsplit("Query execution time:", 1)[0].strip()
    if not text:
        return []
    parsed = json.loads(text)
    if not isinstance(parsed, list):
        raise RuntimeError("Unexpected MySQL response format (expected JSON array).")
    return [row for row in parsed if isinstance(row, dict)]


def _char_literal(value: str) -> str:
    """Encode an ASCII/Unicode string via SQL CHAR(...) to avoid quote injection."""
    codes = ",".join(str(b) for b in value.encode("utf-8"))
    return f"CONVERT(CHAR({codes}) USING utf8mb4)"


def _row_get(row: dict[str, Any], *keys: str) -> Any:
    lower_map = {str(k).lower(): v for k, v in row.items()}
    for k in keys:
        if k.lower() in lower_map:
            return lower_map[k.lower()]
    return None


def _resolve_mysql_server_name(mcp_manager: MCPManager) -> str:
    for name, srv in mcp_manager.servers.items():
        if "mysql" in name.lower() and srv.enabled:
            return name
    return "mysql"


async def resolve_database_name(
    mcp_manager: MCPManager,
    requested_db: str,
) -> tuple[str | None, list[str], str]:
    """Resolve requested_db strictly via SHOW DATABASES without probing table contents."""
    srv_name = _resolve_mysql_server_name(mcp_manager)
    raw = await mcp_manager.call_server_tool(
        srv_name, "mysql_query", {"sql": "SHOW DATABASES;"}, max_chars=200_000
    )
    rows = _parse_mysql_json(raw)
    all_dbs = [
        str(_row_get(r, "Database", "SCHEMA_NAME") or "").strip()
        for r in rows
    ]
    client_dbs = [d for d in all_dbs if d and d.lower() not in _SYSTEM_SCHEMAS]

    needle = str(requested_db or "").strip()
    if not needle:
        return None, client_dbs, "Please specify which client database you want to inspect."

    for d in client_dbs:
        if d.lower() == needle.lower():
            return d, [d], ""

    partial = [d for d in client_dbs if needle.lower() in d.lower()]
    if len(partial) == 1:
        return partial[0], partial, ""
    if len(partial) > 1:
        return (
            None,
            partial,
            f"Multiple databases match {requested_db!r}: {', '.join(partial)}. Ask which one to use.",
        )
    return (
        None,
        client_dbs,
        f"Database {requested_db!r} not found. Available client databases: {', '.join(client_dbs)}.",
    )


def _catalog_file(catalog_dir: Path, db_name: str) -> Path:
    safe = db_name if _SAFE_DB_NAME_RE.match(db_name) else re.sub(r"[^A-Za-z0-9_.-]+", "_", db_name)
    return catalog_dir / f"{safe}.json"


async def learn_database_schema(
    mcp_manager: MCPManager,
    database: str,
    catalog_dir: Path | None = None,
    refresh: bool = False,
) -> tuple[dict[str, Any] | None, str]:
    """Index all tables, views, row counts, and columns for one database and persist to JSON."""
    db_name, _matches, err_msg = await resolve_database_name(mcp_manager, database)
    if db_name is None:
        return None, err_msg

    cdir = get_db_catalog_dir(catalog_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    path = _catalog_file(cdir, db_name)

    if path.is_file() and not refresh:
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and isinstance(cached.get("tables"), dict):
                return cached, f"Loaded cached schema for `{db_name}` ({path})."
        except Exception:
            pass

    srv_name = _resolve_mysql_server_name(mcp_manager)
    db_expr = _char_literal(db_name)

    tables_raw: list[dict[str, Any]] = []
    offset = 0
    while True:
        sql = (
            "SELECT table_name, table_type, table_rows "
            "FROM information_schema.tables "
            f"WHERE table_schema = {db_expr} "
            f"ORDER BY table_name LIMIT 500 OFFSET {offset};"
        )
        batch = _parse_mysql_json(
            await mcp_manager.call_server_tool(srv_name, "mysql_query", {"sql": sql}, max_chars=500_000)
        )
        tables_raw.extend(batch)
        if len(batch) < 500:
            break
        offset += 500

    cols_raw: list[dict[str, Any]] = []
    offset = 0
    while True:
        sql = (
            "SELECT table_name, column_name, data_type, column_key "
            "FROM information_schema.columns "
            f"WHERE table_schema = {db_expr} "
            f"ORDER BY table_name, ordinal_position LIMIT 4000 OFFSET {offset};"
        )
        batch = _parse_mysql_json(
            await mcp_manager.call_server_tool(srv_name, "mysql_query", {"sql": sql}, max_chars=800_000)
        )
        cols_raw.extend(batch)
        if len(batch) < 4000:
            break
        offset += 4000

    tables_map: dict[str, dict[str, Any]] = {}
    for row in tables_raw:
        tname = str(_row_get(row, "table_name") or "").strip()
        if not tname:
            continue
        tables_map[tname] = {
            "type": str(_row_get(row, "table_type") or "BASE TABLE"),
            "rows": _row_get(row, "table_rows"),
            "columns": [],
        }

    for row in cols_raw:
        tname = str(_row_get(row, "table_name") or "").strip()
        cname = str(_row_get(row, "column_name") or "").strip()
        dtype = str(_row_get(row, "data_type") or "").strip()
        ckey = str(_row_get(row, "column_key") or "").strip()
        if not tname or not cname:
            continue
        entry = tables_map.setdefault(tname, {"type": "BASE TABLE", "rows": None, "columns": []})
        col_item: dict[str, str] = {"name": cname, "type": dtype}
        if ckey:
            col_item["key"] = ckey
        entry["columns"].append(col_item)

    catalog = {
        "database": db_name,
        "indexed_at": datetime.now(_IST).isoformat(),
        "table_count": len(tables_map),
        "column_count": sum(len(v["columns"]) for v in tables_map.values()),
        "tables": tables_map,
    }
    path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")
    return catalog, f"Indexed and saved `{db_name}` schema ({catalog['table_count']} tables/views, {catalog['column_count']} columns) to {path}."


def _expand_query_tokens(query: str) -> list[str]:
    base = [tok for tok in re.split(r"[^A-Za-z0-9]+", (query or "").lower()) if len(tok) >= 2]
    expanded: list[str] = []
    seen: set[str] = set()
    for tok in base:
        for cand in (tok, *_SYNONYMS.get(tok, ())):
            if cand not in seen:
                seen.add(cand)
                expanded.append(cand)
    return expanded


def search_catalog_dict(
    catalog: dict[str, Any], query: str, limit: int = 12
) -> list[tuple[int, str, dict[str, Any]]]:
    """Score and rank tables/views in a single DB catalog by table & column name matches."""
    tables: dict[str, dict[str, Any]] = catalog.get("tables") or {}
    raw_tokens = [tok for tok in re.split(r"[^A-Za-z0-9]+", (query or "").lower()) if len(tok) >= 2]
    tokens = _expand_query_tokens(query)
    if not tokens:
        items = [(int(v.get("rows") or 0), k, v) for k, v in tables.items()]
        items.sort(key=lambda x: (-x[0], x[1].lower()))
        return items[:limit]

    scored: list[tuple[int, str, dict[str, Any]]] = []
    q_lower = query.strip().lower()
    raw_set = set(raw_tokens)
    for tname, info in tables.items():
        tlow = tname.lower()
        score = 0
        if q_lower and q_lower in tlow:
            score += 40
        for tok in raw_tokens:
            if tok in tlow:
                score += 30
        for tok in tokens:
            if tok not in raw_set and tok in tlow:
                score += 10
        col_score = 0
        cols = info.get("columns") or []
        for col in cols:
            clow = str(col.get("name") or "").lower()
            matched_tok = False
            for tok in raw_tokens:
                if tok in clow:
                    col_score += 4
                    matched_tok = True
                    break
            if not matched_tok:
                for tok in tokens:
                    if tok in clow:
                        col_score += 2
                        break
        score += min(16, col_score)
        if score > 0:
            rows_val = info.get("rows")
            if rows_val is None or rows_val > 0:
                score += 8
            scored.append((score, tname, info))

    scored.sort(key=lambda x: (-x[0], -int(x[2].get("rows") or 0), x[1].lower()))
    return scored[:limit]


def format_catalog_summary(catalog: dict[str, Any], status_note: str) -> str:
    """Format a compact overview of a learned database schema."""
    db_name = catalog.get("database", "")
    tables: dict[str, dict[str, Any]] = catalog.get("tables") or {}
    lines = [
        status_note,
        f"Database: `{db_name}` | Tables & Views: {len(tables)} | Total Columns: {catalog.get('column_count', 0)}",
        "",
        "Populated tables & views (use `mysql_search_schema` with topic keywords to inspect exact columns):",
    ]
    ranked = sorted(
        tables.items(),
        key=lambda kv: (-int(kv[1].get("rows") or 0), kv[0].lower()),
    )
    for tname, info in ranked[:35]:
        rcount = info.get("rows")
        rlabel = f"~{rcount:,} rows" if rcount is not None else "view"
        col_names = [c["name"] for c in (info.get("columns") or [])[:8]]
        more = f" (+{len(info.get('columns', [])) - 8})" if len(info.get("columns", [])) > 8 else ""
        lines.append(f"- `{db_name}.{tname}` ({rlabel}): {', '.join(col_names)}{more}")
    if len(ranked) > 35:
        lines.append(f"... ({len(ranked) - 35} more objects cached; call `mysql_search_schema` to filter)")
    return "\n".join(lines)


def build_db_catalog_tools(
    mcp_manager: MCPManager,
    catalog_dir: Path | None = None,
) -> dict[str, ToolSpec]:
    """Create persistent read-only schema learning & searching tools for active MySQL MCP."""

    async def mysql_learn_schema(args: dict[str, Any]) -> str:
        db = str(args.get("database") or "").strip()
        refresh = bool(args.get("refresh", False))
        catalog, note = await learn_database_schema(
            mcp_manager, db, catalog_dir=catalog_dir, refresh=refresh
        )
        if catalog is None:
            return note
        return format_catalog_summary(catalog, note)

    async def mysql_search_schema(args: dict[str, Any]) -> str:
        db = str(args.get("database") or "").strip()
        query = str(args.get("query") or "").strip()
        limit = max(1, min(25, int(args.get("limit") or 12)))
        refresh = bool(args.get("refresh", False))

        catalog, note = await learn_database_schema(
            mcp_manager, db, catalog_dir=catalog_dir, refresh=refresh
        )
        if catalog is None:
            return note

        db_name = catalog["database"]
        matches = search_catalog_dict(catalog, query, limit=limit)
        if not matches:
            return (
                f"No tables or columns in `{db_name}` matched `{query}` "
                f"(searched {catalog.get('table_count', 0)} tables/views). "
                "Try broader keywords or call `mysql_learn_schema` to see all tables."
            )

        lines = [
            f"Matches in `{db_name}` for `{query}` ({note}):",
            "",
        ]
        for _score, tname, info in matches:
            rcount = info.get("rows")
            rlabel = f"~{rcount:,} rows" if rcount is not None else str(info.get("type", "VIEW"))
            cols = [f"{c['name']} ({c['type']})" for c in (info.get("columns") or [])]
            lines.append(f"### `{db_name}.{tname}` [{rlabel}]")
            lines.append("Columns: " + ", ".join(cols[:60]))
            if len(cols) > 60:
                lines.append(f"... (+{len(cols) - 60} more columns)")
            lines.append("")
        return "\n".join(lines).strip()

    return {
        "mysql_learn_schema": ToolSpec(
            name="mysql_learn_schema",
            description="Index and persistently save all tables, views, row counts, and columns of ONE client MySQL database to local cache for fast accurate future queries.",
            parameters={
                "type": "object",
                "properties": {
                    "database": {
                        "type": "string",
                        "description": "Target client database/schema name (e.g. 'ABT').",
                    },
                    "refresh": {
                        "type": "boolean",
                        "description": "Set true to re-scan live MySQL instead of reading cached schema.",
                    },
                },
                "required": ["database"],
            },
            is_write=False,
            handler=mysql_learn_schema,
        ),
        "mysql_search_schema": ToolSpec(
            name="mysql_search_schema",
            description="Search cached tables, views, and exact column names inside ONE client database by topic (e.g. 'stock store bin', 'customer dispatch'). Auto-indexes and saves the database schema on first use.",
            parameters={
                "type": "object",
                "properties": {
                    "database": {
                        "type": "string",
                        "description": "Target client database/schema name (e.g. 'ABT').",
                    },
                    "query": {
                        "type": "string",
                        "description": "Topic or table/column keywords (e.g. 'stock', 'StoreMaster', 'customer order').",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max matching tables to return (default 12).",
                    },
                    "refresh": {
                        "type": "boolean",
                        "description": "Set true to refresh schema cache from MySQL.",
                    },
                },
                "required": ["database", "query"],
            },
            is_write=False,
            handler=mysql_search_schema,
        ),
    }
