---
name: data-charts-and-reports
description: Build interactive charts (inline or standalone HTML dashboards) and export formatted PDF, Word (DOCX), Excel (XLSX), or CSV reports from fetched data.
---

# Data Visualization & Report Generation

Use this skill whenever the user asks Nemo to visualize fetched data (MySQL, files, web pages) as an **interactive graph/chart** or export a **PDF, Word (.docx), Excel (.xlsx), or CSV** report.

## 1. Choosing the Right Output

- **In `readonly` mode (quick visual inside chat):**
  Emit a fenced ```` ```nemo-chart ```` JSON block directly in your final response so the UI renders an interactive chart (Bar / Line / Pie / Doughnut switcher, hover tooltips, PNG & CSV download) with zero disk writes:
  ````markdown
  ```nemo-chart
  {
    "title": "Top 5 Customers by Orders",
    "type": "bar",
    "summary": "Fetched from ABT schema",
    "labels": ["Alpha", "Beta", "Gamma"],
    "datasets": [{"label": "Orders", "data": [42, 31, 19]}]
  }
  ```
  ````
- **In `edit` mode (exportable files inside `reports/`):**
  - **Interactive HTML Dashboard:** call `generate_chart` (`path: "reports/<name>.html"`) with `title`, `chart_type`, `labels`, `datasets`, optional `kpis`, and optional `table` (`headers`, `rows`).
  - **PDF / Word / Excel / CSV Reports:** call `generate_report` with `format` (`pdf`, `docx`, `xlsx`, `csv`, or `html`), `path` (e.g. `"reports/abt_summary.pdf"` or `"reports/abt_summary.xlsx"`), `title`, `summary`, `kpis`, `headers`, `rows`, optional `chart` (embeds a native Excel chart in `.xlsx` and a chart image in `.pdf`/`.docx`), and optional `notes`.

## 2. Rules

1. **Fetch real data first:** Never fabricate numbers, categories, or KPIs—every chart value and table row must come directly from observed tool outputs.
2. **Keep `.xlsx` numeric:** Pass numeric columns as plain numbers (or clean numeric strings) so native Excel charts plot accurately.
3. **Never put secrets in reports:** Omit passwords, API keys, tokens, and OTPs from exported files and charts.
