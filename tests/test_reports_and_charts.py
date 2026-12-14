"""Tests for interactive charts, PDF/DOCX/XLSX/CSV reports, and secure file downloads."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import docx
from fastapi.testclient import TestClient
import openpyxl

from nemo.audit import AuditLogger
from nemo.config import NemoConfig
from nemo.llm import NemotronClient
from nemo.memory import SessionStore
from nemo.ratelimit import SharedRateLimiter
from nemo.safety import ApprovalRequest, SafetyPolicy
from nemo.tools import build_builtin_tools
from nemo.web.server import create_app


def test_generate_chart_and_all_report_formats(tmp_path: Path) -> None:
    async def _run() -> None:
        prompts: list[str] = []

        async def approve(req: ApprovalRequest) -> bool:
            prompts.append(req.tool_name)
            return True

        safety = SafetyPolicy(
            mode="edit",
            allowed_roots=[tmp_path],
            approve_fn=approve,
            approval_policy="critical",
        )
        tools = build_builtin_tools(safety)
        assert {"generate_chart", "generate_report"} <= set(tools)

        chart_spec = {
            "title": "ABT Orders by City",
            "chart_type": "bar",
            "labels": ["Pune", "Mumbai", "Delhi"],
            "datasets": [{"label": "Orders", "data": [42, 31, 18]}],
        }

        # Interactive HTML chart
        ok_html, _ = await safety.authorize(
            "generate_chart", {"path": "reports/abt.html"}, is_write_tool=True
        )
        assert ok_html
        res_html = await tools["generate_chart"].handler(
            {
                "path": "reports/abt.html",
                "title": "ABT Orders Dashboard",
                "chart_type": "bar",
                "labels": ["Pune", "Mumbai"],
                "datasets": [{"label": "Orders", "data": [42, 31]}],
                "kpis": [{"label": "Total Orders", "value": "73"}],
                "table": {"headers": ["City", "Orders"], "rows": [["Pune", 42], ["Mumbai", 31]]},
            }
        )
        assert "Generated interactive HTML chart" in res_html
        html_file = tmp_path / "reports" / "abt.html"
        assert html_file.is_file()
        html_txt = html_file.read_text(encoding="utf-8")
        assert "ABT Orders Dashboard" in html_txt
        assert "<canvas" in html_txt

        # Excel (.xlsx) with native chart
        res_xlsx = await tools["generate_report"].handler(
            {
                "path": "reports/abt.xlsx",
                "format": "xlsx",
                "title": "ABT Monthly Report",
                "summary": "Summary from ABT",
                "kpis": [{"label": "Revenue", "value": "₹91,000"}],
                "headers": ["City", "Orders"],
                "rows": [["Pune", 42], ["Mumbai", 31], ["Delhi", 18]],
                "chart": chart_spec,
            }
        )
        assert "Generated XLSX report" in res_xlsx
        wb = openpyxl.load_workbook(tmp_path / "reports" / "abt.xlsx")
        assert "Report" in wb.sheetnames
        assert "ChartData" in wb.sheetnames
        assert len(wb["Report"]._charts) == 1

        # Word (.docx)
        res_docx = await tools["generate_report"].handler(
            {
                "path": "reports/abt.docx",
                "format": "docx",
                "title": "ABT Executive Doc",
                "summary": "Key takeaways — ABT",
                "kpis": [{"label": "Total", "value": "91"}],
                "headers": ["City", "Orders"],
                "rows": [["Pune", 42], ["Mumbai", 31]],
                "chart": chart_spec,
                "notes": ["Focus on Pune fulfillment."],
            }
        )
        assert "Generated DOCX report" in res_docx
        doc = docx.Document(str(tmp_path / "reports" / "abt.docx"))
        assert any("ABT Executive Doc" in p.text for p in doc.paragraphs)
        assert len(doc.tables) == 1

        # PDF (.pdf) including Unicode punctuation & Rupee symbol
        res_pdf = await tools["generate_report"].handler(
            {
                "path": "reports/abt.pdf",
                "format": "pdf",
                "title": "ABT Sales — Q4 ₹ Summary",
                "summary": "Top cities • verified from ABT",
                "kpis": [{"label": "Total ₹", "value": "₹91,000"}],
                "headers": ["City", "Orders"],
                "rows": [["Pune", 42], ["Mumbai", 31]],
                "chart": chart_spec,
                "notes": ["Verified read-only snapshot."],
            }
        )
        assert "Generated PDF report" in res_pdf
        pdf_bytes = (tmp_path / "reports" / "abt.pdf").read_bytes()
        assert pdf_bytes.startswith(b"%PDF-")

        # CSV (.csv)
        res_csv = await tools["generate_report"].handler(
            {
                "path": "reports/abt.csv",
                "format": "csv",
                "title": "ABT CSV",
                "headers": ["City", "Orders"],
                "rows": [["Pune", 42], ["Mumbai", 31]],
            }
        )
        assert "Generated CSV report" in res_csv
        assert "Pune,42" in (tmp_path / "reports" / "abt.csv").read_text(encoding="utf-8-sig")

        # Critical-only policy skipped routine approval prompts for chart/report tools
        assert prompts == []

        # Path escape and secret filenames remain blocked
        bad = tools["generate_report"].preflight({"path": "../escape.pdf"})
        assert bad is not None and "Blocked:" in bad
        bad_env = tools["generate_report"].preflight({"path": ".env"})
        assert bad_env is not None and "Blocked:" in bad_env

    asyncio.run(_run())


def test_web_download_endpoint_security_and_delivery(tmp_path: Path) -> None:
    report_dir = tmp_path / "reports"
    report_dir.mkdir()
    sample_html = report_dir / "chart.html"
    sample_html.write_text("<h1>Hello Chart</h1>", encoding="utf-8")
    (tmp_path / ".env").write_text("NVIDIA_API_KEY=nvapi-secret\n", encoding="utf-8")

    cfg = NemoConfig(allowed_roots=[str(tmp_path)], web_token="dl-tok-999", web_port=8765)
    app = create_app(
        config=cfg,
        session_store=SessionStore(tmp_path / "nemo.db"),
        audit_logger=AuditLogger(tmp_path / "audit.jsonl"),
        memory_path=tmp_path / "memory.md",
        rate_limiter=SharedRateLimiter(min_gap=0.0),
        llm_client=NemotronClient(cfg, api_key="k", client=SimpleNamespace()),  # type: ignore[arg-type]
        disable_mcp=True,
    )

    with TestClient(app) as client:
        assert client.get("/api/files/download?path=reports/chart.html").status_code == 401

        ok = client.get(
            "/api/files/download?path=reports/chart.html&inline=1",
            headers={"X-Nemo-Token": "dl-tok-999"},
        )
        assert ok.status_code == 200
        assert "Hello Chart" in ok.text
        assert "inline" in ok.headers.get("content-disposition", "")

        # Secret files & escapes forbidden even with valid token
        assert (
            client.get(
                "/api/files/download?path=.env",
                headers={"X-Nemo-Token": "dl-tok-999"},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/files/download?path=../outside.txt",
                headers={"X-Nemo-Token": "dl-tok-999"},
            ).status_code
            == 403
        )
