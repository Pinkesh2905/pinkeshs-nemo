"""Interactive chart (HTML) and formatted report (PDF, DOCX, XLSX, CSV) generation tools."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import html
import io
import json
from pathlib import Path
from typing import Any

from nemo.safety import (
    PathSafetyError,
    SafetyPolicy,
    check_sensitive_file_access,
    redact_secrets_in_text,
)
from nemo.tools.builtin import ToolSpec

_IST = timezone(timedelta(hours=5, minutes=30))
_PALETTE = [
    "#1F1F22",
    "#E6A800",
    "#2563EB",
    "#059669",
    "#DC2626",
    "#7C3AED",
    "#D97706",
    "#0891B2",
]


def _ist_stamp() -> str:
    return datetime.now(_IST).strftime("%Y-%m-%d %H:%M IST")


def _safe_str(val: Any) -> str:
    if val is None:
        return ""
    return redact_secrets_in_text(str(val))


def _pdf_text(val: Any) -> str:
    """Normalize text for built-in PDF Helvetica (Latin-1 safe, zero Unicode crash)."""
    s = _safe_str(val)
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2026": "...",
        "\u20b9": "Rs.",
        "\u00a0": " ",
        "\u2192": "->",
    }
    for src, dst in replacements.items():
        s = s.replace(src, dst)
    return s.encode("latin-1", errors="replace").decode("latin-1")


def _to_number(val: Any) -> float | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        cleaned = val.strip().replace(",", "")
        if cleaned.startswith(("Rs.", "$", "₹")):
            cleaned = cleaned.lstrip("Rs.$₹ ").strip()
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _normalize_excel_cell(val: Any) -> Any:
    if val is None or isinstance(val, (int, float, bool)):
        return val
    num = _to_number(val)
    if num is not None and isinstance(val, str) and val.strip().replace(",", "").replace(".", "", 1).lstrip("-").isdigit():
        return int(num) if num.is_integer() else num
    return _safe_str(val)


def _render_chart_png_bytes(
    chart: dict[str, Any], width: int = 1100, height: int = 520
) -> bytes | None:
    """Render a crisp 2x chart PNG in memory via Pillow for embedding in DOCX/PDF."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    labels = [_safe_str(x) for x in (chart.get("labels") or [])]
    datasets = chart.get("datasets") or []
    if not labels or not datasets:
        return None

    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    title = _safe_str(chart.get("title") or "Chart")
    draw.text((36, 20), title[:90], fill=(31, 31, 34))

    chart_type = str(chart.get("chart_type") or chart.get("type") or "bar").lower()
    left, top, right, bottom = 90, 68, width - 40, height - 76
    draw.rectangle([left, top, right, bottom], outline=(231, 227, 218), width=2)

    all_vals = [
        float(_to_number(v) or 0.0)
        for ds in datasets
        for v in (ds.get("data") or [])
    ]
    max_val = max(all_vals) if all_vals else 1.0
    if max_val <= 0:
        max_val = 1.0

    # Gridlines + Y labels
    for step in range(5):
        y = bottom - int((bottom - top) * step / 4)
        draw.line([(left, y), (right, y)], fill=(238, 235, 228), width=1)
        y_val = max_val * step / 4
        lbl = f"{y_val:,.0f}" if y_val >= 10 or y_val == 0 else f"{y_val:.2f}"
        draw.text((16, y - 6), lbl, fill=(107, 106, 102))

    n_cats = len(labels)
    n_ds = max(1, len(datasets))
    slot_w = max(12.0, (right - left) / max(1, n_cats))

    if chart_type == "line":
        for d_idx, ds in enumerate(datasets):
            col_hex = _PALETTE[d_idx % len(_PALETTE)].lstrip("#")
            col = tuple(int(col_hex[i : i + 2], 16) for i in (0, 2, 4))
            pts: list[tuple[int, int]] = []
            vals = ds.get("data") or []
            for i in range(n_cats):
                v = float(_to_number(vals[i]) or 0.0) if i < len(vals) else 0.0
                px = int(left + slot_w * (i + 0.5))
                py = int(bottom - (v / max_val) * (bottom - top - 16))
                pts.append((px, py))
            if len(pts) >= 2:
                draw.line(pts, fill=col, width=4)
            for px, py in pts:
                draw.ellipse([px - 5, py - 5, px + 5, py + 5], fill=col)
    else:
        group_w = slot_w * 0.72
        bar_w = max(6.0, group_w / n_ds)
        for i in range(n_cats):
            gx = left + slot_w * i + (slot_w - group_w) / 2
            for d_idx, ds in enumerate(datasets):
                col_hex = _PALETTE[d_idx % len(_PALETTE)].lstrip("#")
                col = tuple(int(col_hex[i2 : i2 + 2], 16) for i2 in (0, 2, 4))
                vals = ds.get("data") or []
                v = float(_to_number(vals[i]) or 0.0) if i < len(vals) else 0.0
                bh = int((v / max_val) * (bottom - top - 16))
                x0 = int(gx + d_idx * bar_w + 1)
                x1 = int(x0 + bar_w - 2)
                y0 = bottom - bh
                draw.rectangle([x0, y0, max(x0 + 2, x1), bottom], fill=col)

    # X labels (thin out if many)
    stride = max(1, n_cats // 10)
    for i in range(0, n_cats, stride):
        lx = int(left + slot_w * i + 4)
        draw.text((lx, bottom + 10), labels[i][:14], fill=(31, 31, 34))

    # Legend
    lx = left
    for d_idx, ds in enumerate(datasets[:6]):
        col_hex = _PALETTE[d_idx % len(_PALETTE)].lstrip("#")
        col = tuple(int(col_hex[i2 : i2 + 2], 16) for i2 in (0, 2, 4))
        lbl = _safe_str(ds.get("label") or f"Series {d_idx + 1}")[:22]
        draw.rectangle([lx, height - 28, lx + 14, height - 14], fill=col)
        draw.text((lx + 20, height - 28), lbl, fill=(31, 31, 34))
        lx += 28 + len(lbl) * 7

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def build_interactive_html(spec: dict[str, Any]) -> str:
    """Build a standalone, offline-ready interactive HTML chart/report dashboard."""
    title = html.escape(_safe_str(spec.get("title") or "Nemo Report"))
    subtitle = html.escape(_safe_str(spec.get("subtitle") or f"Generated {_ist_stamp()}"))
    summary = html.escape(_safe_str(spec.get("summary") or ""))
    payload_json = json.dumps(spec, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{title} — Pinkesh's Nemo</title>
<style>
  :root {{ --bg:#F8F6F1; --surface:#FFFFFF; --ink:#1F1F22; --muted:#6B6A66; --yellow:#FFD447; --border:#E7E3DA; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--ink); font-family:"Segoe UI",system-ui,sans-serif; }}
  .wrap {{ max-width:1100px; margin:0 auto; display:flex; flex-direction:column; gap:16px; }}
  .hdr {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:flex-start; gap:12px; background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:18px 20px; }}
  h1 {{ margin:0; font-size:22px; text-decoration:underline 4px var(--yellow); text-underline-offset:4px; }}
  .sub {{ margin:6px 0 0; color:var(--muted); font-size:13px; }}
  .actions {{ display:flex; flex-wrap:wrap; gap:8px; }}
  button, select {{ border:1px solid var(--border); border-radius:9px; padding:7px 12px; font-size:12.5px; cursor:pointer; background:var(--surface); color:var(--ink); }}
  button.primary {{ background:var(--ink); color:#fff; border-color:var(--ink); }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(165px,1fr)); gap:12px; }}
  .kpi {{ background:var(--surface); border:1px solid var(--border); border-radius:14px; padding:14px 16px; }}
  .kpi-lbl {{ font-size:12px; color:var(--muted); }}
  .kpi-val {{ font-size:22px; font-weight:700; margin-top:4px; }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:16px; padding:18px; position:relative; }}
  canvas {{ width:100%; height:360px; display:block; }}
  .tip {{ position:fixed; pointer-events:none; background:var(--ink); color:#fff; padding:6px 10px; border-radius:8px; font-size:12px; display:none; z-index:20; box-shadow:0 6px 18px rgba(0,0,0,.2); }}
  .legend {{ display:flex; flex-wrap:wrap; gap:12px; margin-top:10px; font-size:12.5px; }}
  .legend-item {{ display:inline-flex; align-items:center; gap:6px; cursor:pointer; }}
  .swatch {{ width:12px; height:12px; border-radius:3px; }}
  .tbl-tools {{ display:flex; justify-content:space-between; align-items:center; gap:10px; margin-bottom:10px; }}
  .tbl-tools input {{ padding:7px 10px; border:1px solid var(--border); border-radius:9px; width:260px; max-width:100%; }}
  .tbl-wrap {{ overflow:auto; max-height:420px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:left; padding:8px 10px; border-bottom:1px solid var(--border); }}
  th {{ background:#FAF8F3; position:sticky; top:0; cursor:pointer; }}
  @media print {{ .actions,.tbl-tools {{ display:none; }} body {{ padding:0; background:#fff; }} }}
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div>
      <h1>{title}</h1>
      <div class="sub">{subtitle}</div>
      {f'<p style="margin:10px 0 0;font-size:13.5px;">{summary}</p>' if summary else ''}
    </div>
    <div class="actions">
      <select id="type-sel" aria-label="Chart type">
        <option value="bar">Bar Chart</option>
        <option value="line">Line Chart</option>
        <option value="pie">Pie Chart</option>
        <option value="doughnut">Doughnut Chart</option>
      </select>
      <button id="png-btn" type="button">Download PNG</button>
      <button id="csv-btn" type="button">Download CSV</button>
      <button class="primary" type="button" onclick="window.print()">Print / Save PDF</button>
    </div>
  </div>
  <div id="kpis" class="kpis" hidden></div>
  <div id="chart-card" class="card" hidden>
    <canvas id="cv"></canvas>
    <div id="legend" class="legend"></div>
  </div>
  <div id="table-card" class="card" hidden>
    <div class="tbl-tools">
      <strong>Data Table</strong>
      <input id="search" type="search" placeholder="Filter rows..." />
    </div>
    <div class="tbl-wrap"><table id="tbl"></table></div>
  </div>
</div>
<div id="tip" class="tip"></div>
<script>
const SPEC = {payload_json};
const PALETTE = {json.dumps(_PALETTE)};
const kpisEl = document.getElementById("kpis");
const chartCard = document.getElementById("chart-card");
const tableCard = document.getElementById("table-card");
const cv = document.getElementById("cv");
const tip = document.getElementById("tip");
const legendEl = document.getElementById("legend");
const typeSel = document.getElementById("type-sel");

if (Array.isArray(SPEC.kpis) && SPEC.kpis.length) {{
  kpisEl.hidden = false;
  for (const k of SPEC.kpis) {{
    const d = document.createElement("div");
    d.className = "kpi";
    d.innerHTML = `<div class="kpi-lbl"></div><div class="kpi-val"></div>`;
    d.querySelector(".kpi-lbl").textContent = k.label || "";
    d.querySelector(".kpi-val").textContent = k.value ?? "";
    kpisEl.appendChild(d);
  }}
}}

const chartSpec = SPEC.chart || (SPEC.labels ? SPEC : null);
let hitTargets = [];
const hiddenSeries = new Set();
let chartType = (chartSpec && (chartSpec.chart_type || chartSpec.type)) || "bar";
typeSel.value = ["bar","line","pie","doughnut"].includes(chartType) ? chartType : "bar";

function drawChart() {{
  if (!chartSpec || !Array.isArray(chartSpec.labels) || !Array.isArray(chartSpec.datasets)) return;
  chartCard.hidden = false;
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth || 900;
  const H = 360;
  cv.width = W * dpr;
  cv.height = H * dpr;
  const ctx = cv.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, H);
  hitTargets = [];

  const labels = chartSpec.labels;
  const dsList = chartSpec.datasets.map((d, idx) => ({{ ...d, _idx: idx }}));

  if (chartType === "pie" || chartType === "doughnut") {{
    const ds = dsList.find((d) => !hiddenSeries.has(d._idx)) || dsList[0];
    if (!ds) return;
    const vals = labels.map((_, i) => Math.max(0, Number(ds.data[i] || 0)));
    const total = vals.reduce((a, b) => a + b, 0) || 1;
    const cx = W / 2, cy = H / 2, r = Math.min(W, H) * 0.38;
    let ang = -Math.PI / 2;
    vals.forEach((v, i) => {{
      const slice = (v / total) * Math.PI * 2;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.arc(cx, cy, r, ang, ang + slice);
      ctx.closePath();
      ctx.fillStyle = PALETTE[i % PALETTE.length];
      ctx.fill();
      ctx.strokeStyle = "#fff";
      ctx.lineWidth = 2;
      ctx.stroke();
      hitTargets.push({{ kind:"arc", cx, cy, r, r0: chartType==="doughnut"? r*0.52:0, a0:ang, a1:ang+slice, label: `${{labels[i]}}: ${{v.toLocaleString()}} (${{((v/total)*100).toFixed(1)}}%)` }});
      ang += slice;
    }});
    if (chartType === "doughnut") {{
      ctx.beginPath(); ctx.arc(cx, cy, r * 0.52, 0, Math.PI * 2); ctx.fillStyle = "#fff"; ctx.fill();
    }}
  }} else {{
    const pad = {{ l: 64, r: 24, t: 24, b: 56 }};
    const pw = W - pad.l - pad.r, ph = H - pad.t - pad.b;
    const activeDs = dsList.filter((d) => !hiddenSeries.has(d._idx));
    const allVals = activeDs.flatMap((d) => d.data.map((x) => Number(x || 0)));
    const maxV = Math.max(1, ...allVals);

    ctx.strokeStyle = "#E7E3DA"; ctx.fillStyle = "#6B6A66"; ctx.font = "11px Segoe UI, sans-serif";
    for (let s = 0; s <= 4; s++) {{
      const y = pad.t + ph - (ph * s / 4);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.fillText(Math.round((maxV * s) / 4).toLocaleString(), 8, y + 4);
    }}

    const slotW = pw / Math.max(1, labels.length);
    if (chartType === "line") {{
      for (const ds of activeDs) {{
        const col = PALETTE[ds._idx % PALETTE.length];
        ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.beginPath();
        labels.forEach((lbl, i) => {{
          const v = Number(ds.data[i] || 0);
          const x = pad.l + slotW * (i + 0.5);
          const y = pad.t + ph - (v / maxV) * ph;
          if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          hitTargets.push({{ kind:"pt", x, y, r:8, label: `${{ds.label || "Value"}} — ${{lbl}}: ${{v.toLocaleString()}}` }});
        }});
        ctx.stroke();
        labels.forEach((lbl, i) => {{
          const v = Number(ds.data[i] || 0);
          const x = pad.l + slotW * (i + 0.5);
          const y = pad.t + ph - (v / maxV) * ph;
          ctx.beginPath(); ctx.arc(x, y, 4.5, 0, Math.PI * 2); ctx.fillStyle = col; ctx.fill();
        }});
      }}
    }} else {{
      const gw = slotW * 0.74;
      const bw = gw / Math.max(1, activeDs.length);
      labels.forEach((lbl, i) => {{
        const gx = pad.l + slotW * i + (slotW - gw) / 2;
        activeDs.forEach((ds, j) => {{
          const v = Number(ds.data[i] || 0);
          const bh = (v / maxV) * ph;
          const x = gx + j * bw + 1, y = pad.t + ph - bh, w = Math.max(4, bw - 2);
          ctx.fillStyle = PALETTE[ds._idx % PALETTE.length];
          ctx.fillRect(x, y, w, bh);
          hitTargets.push({{ kind:"rect", x, y, w, h:bh, label: `${{ds.label || "Value"}} — ${{lbl}}: ${{v.toLocaleString()}}` }});
        }});
      }});
    }}
    ctx.fillStyle = "#1F1F22"; ctx.font = "11px Segoe UI, sans-serif";
    const stride = Math.max(1, Math.ceil(labels.length / 12));
    labels.forEach((lbl, i) => {{
      if (i % stride !== 0) return;
      const x = pad.l + slotW * (i + 0.5);
      ctx.save(); ctx.translate(x, pad.t + ph + 14);
      ctx.textAlign = "center"; ctx.fillText(String(lbl).slice(0, 14), 0, 0);
      ctx.restore();
    }});
  }}

  legendEl.innerHTML = "";
  const legendItems = (chartType === "pie" || chartType === "doughnut")
    ? labels.map((l, i) => ({{ label: l, color: PALETTE[i % PALETTE.length], toggle: false }}))
    : dsList.map((d) => ({{ label: d.label || `Series ${{d._idx+1}}`, color: PALETTE[d._idx % PALETTE.length], idx: d._idx, toggle: true }}));
  for (const item of legendItems) {{
    const span = document.createElement("span");
    span.className = "legend-item";
    span.style.opacity = item.toggle && hiddenSeries.has(item.idx) ? "0.4" : "1";
    span.innerHTML = `<span class="swatch"></span><span></span>`;
    span.querySelector(".swatch").style.background = item.color;
    span.querySelector("span:last-child").textContent = item.label;
    if (item.toggle) span.onclick = () => {{ hiddenSeries.has(item.idx) ? hiddenSeries.delete(item.idx) : hiddenSeries.add(item.idx); drawChart(); }};
    legendEl.appendChild(span);
  }}
}}

cv.addEventListener("mousemove", (e) => {{
  const rect = cv.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  let hit = null;
  for (const t of hitTargets) {{
    if (t.kind === "rect" && mx >= t.x && mx <= t.x + t.w && my >= t.y && my <= t.y + t.h) {{ hit = t; break; }}
    if (t.kind === "pt" && Math.hypot(mx - t.x, my - t.y) <= t.r) {{ hit = t; break; }}
    if (t.kind === "arc") {{
      const dist = Math.hypot(mx - t.cx, my - t.cy);
      if (dist >= t.r0 && dist <= t.r) {{
        let a = Math.atan2(my - t.cy, mx - t.cx);
        if (a < -Math.PI / 2) a += Math.PI * 2;
        if (a >= t.a0 && a <= t.a1) {{ hit = t; break; }}
      }}
    }}
  }}
  if (hit) {{
    tip.style.display = "block"; tip.textContent = hit.label;
    tip.style.left = (e.clientX + 12) + "px"; tip.style.top = (e.clientY + 12) + "px";
  }} else {{ tip.style.display = "none"; }}
}});
cv.addEventListener("mouseleave", () => {{ tip.style.display = "none"; }});

typeSel.addEventListener("change", () => {{ chartType = typeSel.value; drawChart(); }});
window.addEventListener("resize", drawChart);
drawChart();

document.getElementById("png-btn").onclick = () => {{
  const a = document.createElement("a");
  a.download = (SPEC.title || "nemo-chart").replace(/[^a-z0-9_-]+/gi, "_") + ".png";
  a.href = cv.toDataURL("image/png");
  a.click();
}};

const tableSpec = SPEC.table || (SPEC.headers ? {{ headers: SPEC.headers, rows: SPEC.rows || [] }} : null);
const csvRows = [];
if (tableSpec && Array.isArray(tableSpec.headers)) {{
  csvRows.push(tableSpec.headers);
  for (const r of tableSpec.rows || []) csvRows.push(r);
}} else if (chartSpec && Array.isArray(chartSpec.labels)) {{
  csvRows.push(["Label", ...chartSpec.datasets.map((d, i) => d.label || `Series ${{i+1}}`)]);
  chartSpec.labels.forEach((lbl, i) => csvRows.push([lbl, ...chartSpec.datasets.map((d) => d.data[i] ?? "")]));
}}

document.getElementById("csv-btn").onclick = () => {{
  const txt = csvRows.map((r) => r.map((c) => `"${{String(c ?? "").replace(/"/g, '""')}}"`).join(",")).join("\\r\\n");
  const blob = new Blob([txt], {{ type: "text/csv;charset=utf-8" }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = (SPEC.title || "nemo-data").replace(/[^a-z0-9_-]+/gi, "_") + ".csv";
  a.click();
}};

if (tableSpec && Array.isArray(tableSpec.headers) && tableSpec.headers.length) {{
  tableCard.hidden = false;
  const tbl = document.getElementById("tbl");
  let sortCol = -1, sortAsc = true, filterQ = "";
  function renderTbl() {{
    const rows = (tableSpec.rows || []).filter((r) => !filterQ || r.some((c) => String(c ?? "").toLowerCase().includes(filterQ)));
    if (sortCol >= 0) {{
      rows.sort((a, b) => {{
        const va = a[sortCol] ?? "", vb = b[sortCol] ?? "";
        const na = Number(va), nb = Number(vb);
        const cmp = (!Number.isNaN(na) && !Number.isNaN(nb)) ? na - nb : String(va).localeCompare(String(vb));
        return sortAsc ? cmp : -cmp;
      }});
    }}
    tbl.innerHTML = "";
    const thead = document.createElement("thead");
    const trH = document.createElement("tr");
    tableSpec.headers.forEach((h, idx) => {{
      const th = document.createElement("th");
      th.textContent = h + (sortCol === idx ? (sortAsc ? " ▲" : " ▼") : "");
      th.onclick = () => {{ sortAsc = sortCol === idx ? !sortAsc : true; sortCol = idx; renderTbl(); }};
      trH.appendChild(th);
    }});
    thead.appendChild(trH);
    const tbody = document.createElement("tbody");
    for (const r of rows) {{
      const tr = document.createElement("tr");
      tableSpec.headers.forEach((_, idx) => {{
        const td = document.createElement("td");
        td.textContent = r[idx] ?? "";
        tr.appendChild(td);
      }});
      tbody.appendChild(tr);
    }}
    tbl.append(thead, tbody);
  }}
  document.getElementById("search").addEventListener("input", (e) => {{ filterQ = e.target.value.trim().toLowerCase(); renderTbl(); }});
  renderTbl();
}}
</script>
</body>
</html>"""


def _write_csv_report(target: Path, headers: list[str], rows: list[list[Any]]) -> None:
    with target.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        if headers:
            writer.writerow([_safe_str(h) for h in headers])
        for row in rows:
            writer.writerow([_safe_str(c) for c in row])


def _write_xlsx_report(
    target: Path,
    title: str,
    subtitle: str,
    summary: str,
    kpis: list[dict[str, Any]],
    headers: list[str],
    rows: list[list[Any]],
    chart: dict[str, Any] | None,
    extra_sheets: list[dict[str, Any]] | None,
) -> None:
    import openpyxl
    from openpyxl.chart import BarChart, LineChart, PieChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Report"

    hdr_fill = PatternFill(start_color="1F1F22", end_color="1F1F22", fill_type="solid")
    accent_fill = PatternFill(start_color="FFF6D6", end_color="FFF6D6", fill_type="solid")
    tbl_hdr_fill = PatternFill(start_color="FFD447", end_color="FFD447", fill_type="solid")

    ws["A1"] = _safe_str(title)
    ws["A1"].font = Font(size=15, bold=True, color="1F1F22")
    ws["A2"] = _safe_str(subtitle or f"Generated {_ist_stamp()}")
    ws["A2"].font = Font(size=10, color="6B6A66")
    cur_row = 4

    if summary:
        ws.cell(row=cur_row, column=1, value=_safe_str(summary)).font = Font(size=10.5)
        cur_row += 2

    if kpis:
        for idx, k in enumerate(kpis, start=1):
            c1 = ws.cell(row=cur_row, column=idx, value=_safe_str(k.get("label")))
            c1.font = Font(size=9, bold=True, color="6B6A66")
            c1.fill = accent_fill
            c2 = ws.cell(row=cur_row + 1, column=idx, value=_normalize_excel_cell(k.get("value")))
            c2.font = Font(size=12, bold=True, color="1F1F22")
            c2.fill = accent_fill
        cur_row += 3

    table_start_row = cur_row
    if headers:
        for col_idx, h in enumerate(headers, start=1):
            cell = ws.cell(row=cur_row, column=col_idx, value=_safe_str(h))
            cell.font = Font(bold=True, color="1F1F22")
            cell.fill = tbl_hdr_fill
            cell.alignment = Alignment(horizontal="left", vertical="center")
        cur_row += 1
        ws.freeze_panes = ws.cell(row=cur_row, column=1)

    for row in rows:
        for col_idx, val in enumerate(row, start=1):
            ws.cell(row=cur_row, column=col_idx, value=_normalize_excel_cell(val))
        cur_row += 1

    # Add optional native Excel chart from explicit chart spec (written onto helper sheet or Data)
    if chart and chart.get("labels") and chart.get("datasets"):
        chart_ws = wb.create_sheet("ChartData")
        c_labels = [_safe_str(x) for x in chart["labels"]]
        c_datasets = chart["datasets"]
        chart_ws.cell(row=1, column=1, value="Category").fill = hdr_fill
        chart_ws.cell(row=1, column=1).font = Font(bold=True, color="FFFFFF")
        for j, ds in enumerate(c_datasets, start=2):
            cell = chart_ws.cell(row=1, column=j, value=_safe_str(ds.get("label") or f"Series {j-1}"))
            cell.fill = hdr_fill
            cell.font = Font(bold=True, color="FFFFFF")
        for i, lbl in enumerate(c_labels, start=2):
            chart_ws.cell(row=i, column=1, value=lbl)
            for j, ds in enumerate(c_datasets, start=2):
                vals = ds.get("data") or []
                v = (_to_number(vals[i - 2]) or 0.0) if (i - 2) < len(vals) else 0.0
                chart_ws.cell(row=i, column=j, value=v)

        ctype = str(chart.get("chart_type") or chart.get("type") or "bar").lower()
        ch: Any
        if ctype == "line":
            ch = LineChart()
        elif ctype in {"pie", "doughnut"}:
            ch = PieChart()
        else:
            ch = BarChart()
        ch.title = _safe_str(chart.get("title") or title)
        ch.width = 18
        ch.height = 10
        data_ref = Reference(
            chart_ws, min_col=2, min_row=1, max_col=1 + len(c_datasets), max_row=1 + len(c_labels)
        )
        cats_ref = Reference(chart_ws, min_col=1, min_row=2, max_row=1 + len(c_labels))
        ch.add_data(data_ref, titles_from_data=True)
        ch.set_categories(cats_ref)
        anchor_row = max(table_start_row + len(rows) + 2, 4)
        ws.add_chart(ch, f"A{anchor_row}")

    for sheet_spec in extra_sheets or []:
        sname = _safe_str(sheet_spec.get("name") or "Data")[:31]
        sws = wb.create_sheet(sname)
        sh_headers = sheet_spec.get("headers") or []
        sh_rows = sheet_spec.get("rows") or []
        r_idx = 1
        if sh_headers:
            for ci, h in enumerate(sh_headers, start=1):
                c = sws.cell(row=1, column=ci, value=_safe_str(h))
                c.font = Font(bold=True)
                c.fill = tbl_hdr_fill
            r_idx = 2
        for r in sh_rows:
            for ci, val in enumerate(r, start=1):
                sws.cell(row=r_idx, column=ci, value=_normalize_excel_cell(val))
            r_idx += 1

    # Auto-fit column widths across all sheets
    for sheet in wb.worksheets:
        for col in sheet.columns:
            max_len = 10
            col_letter = col[0].column_letter
            for cell in col[:80]:
                v = str(cell.value or "")
                max_len = max(max_len, min(42, len(v) + 3))
            sheet.column_dimensions[col_letter].width = max_len

    wb.save(target)


def _write_docx_report(
    target: Path,
    title: str,
    subtitle: str,
    summary: str,
    kpis: list[dict[str, Any]],
    headers: list[str],
    rows: list[list[Any]],
    chart: dict[str, Any] | None,
    notes: list[str],
) -> None:
    import docx
    from docx.shared import Inches, Pt, RGBColor

    doc = docx.Document()
    h = doc.add_heading(_safe_str(title), level=0)
    if h.runs:
        h.runs[0].font.color.rgb = RGBColor(0x1F, 0x1F, 0x22)

    sub_p = doc.add_paragraph(_safe_str(subtitle or f"Generated {_ist_stamp()}"))
    if sub_p.runs:
        sub_p.runs[0].font.size = Pt(10)
        sub_p.runs[0].font.color.rgb = RGBColor(0x6B, 0x6A, 0x66)

    if summary:
        doc.add_heading("Summary", level=1)
        doc.add_paragraph(_safe_str(summary))

    if kpis:
        doc.add_heading("Key Metrics", level=1)
        for k in kpis:
            p = doc.add_paragraph(style="List Bullet")
            run_lbl = p.add_run(f"{_safe_str(k.get('label'))}: ")
            run_lbl.bold = True
            p.add_run(_safe_str(k.get("value")))

    if chart and chart.get("labels") and chart.get("datasets"):
        png_bytes = _render_chart_png_bytes(chart)
        if png_bytes:
            doc.add_heading(_safe_str(chart.get("title") or "Chart"), level=1)
            doc.add_picture(io.BytesIO(png_bytes), width=Inches(6.2))

    if headers or rows:
        doc.add_heading("Data Table", level=1)
        col_count = len(headers) if headers else (max((len(r) for r in rows), default=0))
        if col_count > 0:
            tbl = doc.add_table(rows=1 if headers else 0, cols=col_count)
            tbl.style = "Table Grid"
            if headers:
                for ci, h_txt in enumerate(headers):
                    cell = tbl.rows[0].cells[ci]
                    cell.text = _safe_str(h_txt)
                    for p in cell.paragraphs:
                        for run in p.runs:
                            run.bold = True
            for r in rows[:500]:
                row_cells = tbl.add_row().cells
                for ci in range(col_count):
                    row_cells[ci].text = _safe_str(r[ci]) if ci < len(r) else ""

    if notes:
        doc.add_heading("Notes & Recommendations", level=1)
        for n in notes:
            doc.add_paragraph(_safe_str(n), style="List Bullet")

    doc.save(target)


def _write_pdf_report(
    target: Path,
    title: str,
    subtitle: str,
    summary: str,
    kpis: list[dict[str, Any]],
    headers: list[str],
    rows: list[list[Any]],
    chart: dict[str, Any] | None,
    notes: list[str],
) -> None:
    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Header band
    pdf.set_fill_color(31, 31, 34)
    pdf.rect(0, 0, 210, 24, style="F")
    pdf.set_fill_color(255, 212, 71)
    pdf.rect(0, 24, 210, 2, style="F")
    pdf.set_xy(12, 6)
    pdf.set_text_color(255, 246, 229)
    pdf.set_font("Helvetica", style="B", size=15)
    pdf.cell(0, 8, _pdf_text(title)[:80], new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(12)
    pdf.set_text_color(210, 206, 198)
    pdf.set_font("Helvetica", size=9)
    pdf.cell(0, 5, _pdf_text(subtitle or f"Generated {_ist_stamp()}")[:95], new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(32)
    pdf.set_text_color(31, 31, 34)

    if summary:
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.cell(0, 6, "Summary", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=10)
        pdf.multi_cell(0, 5, _pdf_text(summary))
        pdf.ln(3)

    if kpis:
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.cell(0, 6, "Key Metrics", new_x="LMARGIN", new_y="NEXT")
        box_w = min(60, int(186 / max(1, min(len(kpis), 4))))
        x0 = 12
        y0 = pdf.get_y() + 1
        for idx, k in enumerate(kpis[:4]):
            bx = x0 + idx * (box_w + 2)
            pdf.set_fill_color(250, 248, 243)
            pdf.set_draw_color(231, 227, 218)
            pdf.rect(bx, y0, box_w, 16, style="FD")
            pdf.set_xy(bx + 2, y0 + 2)
            pdf.set_font("Helvetica", size=8)
            pdf.set_text_color(107, 106, 102)
            pdf.cell(box_w - 4, 4, _pdf_text(k.get("label"))[:26])
            pdf.set_xy(bx + 2, y0 + 7)
            pdf.set_font("Helvetica", style="B", size=11)
            pdf.set_text_color(31, 31, 34)
            pdf.cell(box_w - 4, 6, _pdf_text(k.get("value"))[:22])
        pdf.set_y(y0 + 20)

    if chart and chart.get("labels") and chart.get("datasets"):
        png_bytes = _render_chart_png_bytes(chart)
        if png_bytes:
            if pdf.get_y() > 180:
                pdf.add_page()
            pdf.image(io.BytesIO(png_bytes), x=12, w=186)
            pdf.ln(4)

    if headers or rows:
        if pdf.get_y() > 240:
            pdf.add_page()
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.set_text_color(31, 31, 34)
        pdf.cell(0, 7, "Data Table", new_x="LMARGIN", new_y="NEXT")

        col_count = len(headers) if headers else max((len(r) for r in rows), default=0)
        if col_count > 0:
            usable_w = 186
            col_w = usable_w / col_count
            pdf.set_font("Helvetica", style="B", size=8.5)
            if headers:
                pdf.set_fill_color(255, 212, 71)
                for h_txt in headers:
                    pdf.cell(col_w, 7, _pdf_text(h_txt)[:28], border=1, fill=True)
                pdf.ln()
            pdf.set_font("Helvetica", size=8.5)
            for idx, r in enumerate(rows[:500]):
                if idx % 2 == 1:
                    pdf.set_fill_color(250, 248, 243)
                    fill = True
                else:
                    fill = False
                for ci in range(col_count):
                    val = _pdf_text(r[ci]) if ci < len(r) else ""
                    pdf.cell(col_w, 6, val[:28], border=1, fill=fill)
                pdf.ln()

    if notes:
        pdf.ln(4)
        pdf.set_font("Helvetica", style="B", size=11)
        pdf.cell(0, 6, "Notes & Recommendations", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", size=9.5)
        for n in notes:
            pdf.multi_cell(0, 5, f"* {_pdf_text(n)}")

    pdf.output(str(target))


def build_report_tools(
    safety: SafetyPolicy,
    max_tool_chars: int = 15000,
) -> dict[str, ToolSpec]:
    """Create interactive chart and PDF/DOCX/XLSX/CSV report generator tools."""

    def _resolve_output_path(raw_path: str, default_ext: str) -> Path:
        cleaned = str(raw_path or "").strip()
        if not cleaned:
            stamp = datetime.now(_IST).strftime("%Y%m%d-%H%M%S")
            cleaned = f"reports/nemo-report-{stamp}.{default_ext}"
        target = safety.resolve_path(cleaned)
        if err := check_sensitive_file_access(target):
            raise PathSafetyError(err)
        if not target.suffix:
            target = target.with_suffix(f".{default_ext}")
        return target

    def _preflight_report(args: dict[str, Any], default_ext: str) -> str | None:
        raw_path = str(args.get("path") or "").strip()
        if not raw_path:
            return None
        try:
            safety.resolve_path(raw_path)
            target = safety.resolve_path(raw_path)
            if err := check_sensitive_file_access(target):
                return err
        except PathSafetyError as exc:
            return str(exc)
        return None

    async def generate_chart(args: dict[str, Any]) -> str:
        labels = args.get("labels") or []
        datasets = args.get("datasets") or []
        if not labels or not datasets:
            return "Error: 'labels' and 'datasets' must be non-empty."

        target = _resolve_output_path(str(args.get("path") or ""), "html")
        target.parent.mkdir(parents=True, exist_ok=True)
        spec = {
            "title": args.get("title") or "Interactive Chart",
            "subtitle": args.get("subtitle") or f"Generated {_ist_stamp()}",
            "summary": args.get("summary") or "",
            "chart_type": args.get("chart_type") or "bar",
            "labels": labels,
            "datasets": datasets,
            "kpis": args.get("kpis") or [],
            "table": args.get("table") or None,
        }
        html_doc = build_interactive_html(spec)
        target.write_text(html_doc, encoding="utf-8")
        return f"Generated interactive HTML chart at {target} ({len(labels)} categories, {len(datasets)} series)."

    async def generate_report(args: dict[str, Any]) -> str:
        raw_fmt = str(args.get("format") or "").strip().lower()
        raw_path = str(args.get("path") or "").strip()
        inferred = Path(raw_path).suffix.lstrip(".").lower() if raw_path else ""
        fmt = raw_fmt or inferred or "pdf"
        if fmt not in {"pdf", "docx", "xlsx", "csv", "html"}:
            return f"Error: unsupported report format {fmt!r}. Use pdf, docx, xlsx, csv, or html."

        target = _resolve_output_path(raw_path, fmt)
        if target.suffix.lstrip(".").lower() != fmt:
            target = target.with_suffix(f".{fmt}")
        target.parent.mkdir(parents=True, exist_ok=True)

        title = _safe_str(args.get("title") or "Nemo Report")
        subtitle = _safe_str(args.get("subtitle") or f"Generated {_ist_stamp()}")
        summary = _safe_str(args.get("summary") or "")
        kpis = list(args.get("kpis") or [])
        headers = [_safe_str(h) for h in (args.get("headers") or [])]
        rows = list(args.get("rows") or [])
        chart = args.get("chart")
        notes = [_safe_str(n) for n in (args.get("notes") or [])]
        extra_sheets = args.get("sheets")

        if fmt == "csv":
            _write_csv_report(target, headers, rows)
        elif fmt == "xlsx":
            _write_xlsx_report(target, title, subtitle, summary, kpis, headers, rows, chart, extra_sheets)
        elif fmt == "docx":
            _write_docx_report(target, title, subtitle, summary, kpis, headers, rows, chart, notes)
        elif fmt == "pdf":
            _write_pdf_report(target, title, subtitle, summary, kpis, headers, rows, chart, notes)
        elif fmt == "html":
            html_doc = build_interactive_html(
                {
                    "title": title,
                    "subtitle": subtitle,
                    "summary": summary,
                    "kpis": kpis,
                    "chart": chart,
                    "headers": headers,
                    "rows": rows,
                }
            )
            target.write_text(html_doc, encoding="utf-8")

        return f"Generated {fmt.upper()} report at {target} ({len(rows)} row(s))."

    return {
        "generate_chart": ToolSpec(
            name="generate_chart",
            description="Generate an interactive offline HTML chart/dashboard (bar/line/pie/doughnut, tooltips, PNG & CSV export, table) inside an allowed folder.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Output .html path (e.g. 'reports/abt_chart.html')."},
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "summary": {"type": "string"},
                    "chart_type": {"type": "string", "enum": ["bar", "line", "pie", "doughnut"]},
                    "labels": {"type": "array", "items": {"type": "string"}},
                    "datasets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "data": {"type": "array", "items": {"type": "number"}},
                            },
                            "required": ["label", "data"],
                        },
                    },
                    "kpis": {"type": "array", "items": {"type": "object"}},
                    "table": {"type": "object"},
                },
                "required": ["title", "labels", "datasets"],
            },
            is_write=True,
            preflight=lambda a: _preflight_report(a, "html"),
            handler=generate_chart,
        ),
        "generate_report": ToolSpec(
            name="generate_report",
            description="Generate a formatted report file (pdf, docx, xlsx with native Excel charts, csv, or html) inside an allowed folder.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Output path ending in .pdf, .docx, .xlsx, .csv, or .html."},
                    "format": {"type": "string", "enum": ["pdf", "docx", "xlsx", "csv", "html"]},
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "summary": {"type": "string"},
                    "kpis": {"type": "array", "items": {"type": "object"}},
                    "headers": {"type": "array", "items": {"type": "string"}},
                    "rows": {"type": "array", "items": {"type": "array"}},
                    "chart": {"type": "object"},
                    "notes": {"type": "array", "items": {"type": "string"}},
                    "sheets": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["title", "headers", "rows"],
            },
            is_write=True,
            preflight=lambda a: _preflight_report(a, "pdf"),
            handler=generate_report,
        ),
    }
