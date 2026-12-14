<p align="center">
  <img src="src/nemo/web/static/nemo-logo.svg" width="132" alt="Nemo Logo" />
</p>

# Pinkesh's Nemo (`nemo-agent`)

A local-first, security-hardened personal AI agent powered by **NVIDIA Nemotron** (`build.nvidia.com`), featuring a **FastAPI + WebSocket Web UI**, **Windows CLI**, **MCP (Model Context Protocol)** orchestration, **signed-in Chrome automation**, **SQLite session persistence**, and **code-enforced safety guards**.

---

## Highlights

- **Streaming Nemotron Engine (`src/nemo/llm.py`, `src/nemo/ratelimit.py`)**
  - Async OpenAI-compatible client (`nvidia/nemotron-3.5-lightning-30b-a3b` default, `nvidia/nemotron-3.5-super-vl-120b-a12b` alternative) with live `reasoning_content` + `content` streaming and split tool-call delta assembly.
  - Configurable thinking presets (`Off`, `Fast`, `Balanced`, `Deep`) and a shared async **40 RPM sliding-window + minimum-gap rate limiter** with exponential `429` backoff across all CLI & web sessions.
- **Defense-in-Depth Safety (`src/nemo/safety.py`, `src/nemo/audit.py`)**
  - **Read-only by default:** Write tools (`write_file`, `run_command`, mutating MCP/browser tools) are omitted from model tool schemas in `readonly` mode and rejected in code if invoked.
  - **Explicit per-action approval:** Writes, commands, form fills, and risky browser clicks (`Rerun`, `Start`, `Delete`, `Save`, `Publish`, `+`, etc.) require interactive `y/N` confirmation in CLI or an **Approve / Deny** modal in the Web UI.
  - **Credential protection:** Refuses in code to type or fill passwords, OTPs, API keys, or tokens into web pages.
  - **Path & URL confinement:** Resolves `..` and symlink/junction escapes against allowed root directories; restricts browser navigation to an explicit host allowlist (`clappia.com`, `app.vezapp.com` + subdomains).
  - **Append-only audit log:** Every tool authorization decision (`allowed`, `approved`, `denied`, `blocked`) is recorded with secret redaction in `%APPDATA%\nemo\audit.jsonl`.
- **MCP + Real Chrome Control (`src/nemo/mcp_manager.py`, `mcp_servers.json`)**
  - Claude Desktop-compatible `mcpServers` config with `mcp` 1.x/2.x SDK compatibility, minimal per-server environment isolation, and lazy startup (`playwright` connects only on browser/web intent).
  - Drives your existing signed-in Chrome profile (`--extension --profile-dir-name="Profile 2"`) via `@playwright/mcp@latest`.
- **Context Compaction & Hot-Reloading Skills (`src/nemo/agent.py`, `src/nemo/skills.py`)**
  - Keeps only the last 3 full tool outputs in context, truncates oversized outputs, and auto-summarizes long histories when crossing `history_char_budget`.
  - Indexes markdown skills from `skills\*.md` with hot-reload and on-demand `load_skill(name)`.
- **Persistent Sessions & Memory (`src/nemo/memory.py`)**
  - SQLite session history (`%APPDATA%\nemo\nemo.db`) with list, search, resume, delete, and purge.
  - Plain-text persistent notes (`%APPDATA%\nemo\memory.md`) updated via `/remember <note>`.
- **Local Web UI & Always-Available Launcher (`src/nemo/web/`, `src/nemo/service.py`, `src/nemo/tray.py`)**
  - FastAPI + WebSocket server bound strictly to `127.0.0.1:8765`, protected by a generated access token (`?token=` + `HttpOnly` cookie) and WebSocket `Origin` validation.
  - Zero-build static HTML/CSS/JS SPA with `60ms` WebSocket delta batching, `requestAnimationFrame` rendering, collapsible tool/reasoning traces, live `x/40 RPM` meter, `Stop` cancellation, model/thinking/mode selectors, and approval modals.
  - Hidden Windows Task Scheduler logon startup (`nemo service install`), global `nemo.cmd` PATH shim (`nemo shim install`), Desktop shortcut (`nemo shortcut install`), and a zero-dependency pure-Win32 system tray icon + **`Ctrl+Alt+N`** global hotkey (`Open` / `Pause` / `Resume` / `Quit`).

---

## Architecture

```text
C:\Projects\nemotron-agent\
├── pyproject.toml              # Package metadata & `nemo` console entry point
├── mcp_servers.json            # MCP server registry (Playwright enabled, sample servers ready)
├── skills\                     # Markdown skill procedures (hot-reloaded)
├── src\nemo\
│   ├── config.py               # %APPDATA%\nemo\config.toml + .env + keyring credential lookup
│   ├── ratelimit.py            # Shared 40 RPM limiter + 429 exponential backoff
│   ├── llm.py                  # Async streaming Nemotron client + tool-call assembly
│   ├── safety.py               # Modes, path/symlink confinement, URL allowlist, click guard
│   ├── tools\builtin.py        # list_dir, read_file, write_file, run_command
│   ├── mcp_manager.py          # Lazy MCP lifecycle, Windows cmd/npx spawning, 1.x/2.x compat
│   ├── skills.py               # Skill index, frontmatter parser, load_skill tool
│   ├── memory.py               # SQLite session store + memory.md
│   ├── audit.py                # Redacted JSONL audit logger
│   ├── agent.py                # Async tool loop, compaction, auto-summarization
│   ├── doctor.py               # Environment, Chrome profile/extension, MCP & API diagnostics
│   ├── service.py              # Global nemo.cmd shim, Task Scheduler service, Desktop shortcut
│   ├── tray.py                 # Lightweight Win32 tray icon + Ctrl+Alt+N hotkey + uvicorn runner
│   ├── cli.py                  # Global `nemo` CLI commands
│   └── web\                    # FastAPI + WebSocket server & static SPA
└── tests\                      # Pytest suite (37 unit & integration tests)
```

---

## Setup (Windows PowerShell)

### 1. Prerequisites
- Python 3.10+
- Node.js & `npx` (for `@playwright/mcp` and Node-based MCP servers)
- Google Chrome with the **Playwright MCP Bridge** extension (`mmlmfjhmonkocbjadbfplnigmagldckm`) for browser tasks

### 2. Install
```powershell
git clone https://github.com/Pinkesh2905/pinkeshs-nemo.git
cd pinkeshs-nemo
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 3. Configure API Key
Choose any of these (checked in priority order):
- **Environment variable:** `$env:NVIDIA_API_KEY="nvapi-..."`
- **Local `.env` file (gitignored):**
  ```powershell
  Copy-Item .env.example .env
  # Paste your key from https://build.nvidia.com into .env
  ```
- **Windows Credential Manager:**
  ```powershell
  nemo login
  ```

### 4. Run Diagnostics
```powershell
nemo doctor
```
Verifies Python/packages, Node.js/`npx`, `config.toml`, Chrome profiles + Playwright extension, skills, MCP server startup, and NVIDIA API reachability.

---

## Usage

```powershell
# Interactive CLI chat in a specific allowed folder
nemo --dir C:\Projects\agent-test

# One-shot CLI task
nemo run --dir C:\Projects\agent-test "List files and summarize sample.txt"

# Launch Pinkesh's Nemo in its own standalone Windows desktop window (WebView2)
nemo app

# Launch or focus the local Web UI (http://127.0.0.1:8765/?token=...)
nemo web --dir C:\Projects\agent-test
nemo web --open

# Install global `nemo` command, hidden logon service, Desktop app shortcut, and Ctrl+Alt+N tray
nemo service install --start
nemo service status
nemo service uninstall

# Manage skills, config, and saved sessions
nemo skills list
nemo skills show clappia-workflow-log-audit
nemo config show
nemo config set model nvidia/nemotron-3.5-super-vl-120b-a12b
nemo sessions list
nemo sessions resume <id-or-prefix>
nemo sessions search "<query>"
nemo sessions purge
```

### Adding Custom Skills
Drop any `.md` file into `skills\` (or `%APPDATA%\nemo\skills\`) with optional YAML frontmatter:
```markdown
---
name: my-workflow
description: One-line summary shown in Nemo's system prompt index.
---
Step-by-step instructions...
```
Nemo hot-reloads new and edited skill files automatically without restarting.

### Shipped Skills
- `clappia-workflow-log-audit`: read-only Clappia / Vezapp workflow error audit in IST.
- `clappia-app-design-and-workflows`: approval-gated `edit`-mode guide for designing Clappia apps & workflows.
- `workspace-file-check`: fast parallel local workspace inspection & approval-gated editing.
- `mcp-mysql-query`: schema-first, `LIMIT`-bounded SQL querying for MySQL MCP servers.

### Interactive Chat Commands
- `/mode readonly|edit` — toggle read-only vs approval-gated edit mode
- `/remember <note>` — save a persistent note to `memory.md`
- `/memory` — display `memory.md`
- `/skills` — list available skills
- `/clear` — reset current conversation turns

---

## Chrome Side Panel Extension

Open **Pinkesh's Nemo** directly in Chrome's Side Panel alongside any webpage (e.g. Clappia / Vezapp) and optionally share the active tab's title & URL with Nemo.

1. Open `chrome://extensions` in Chrome and toggle **Developer mode** ON.
2. Click **Load unpacked** and select `chrome-extension\` inside this repository.
3. Copy the Extension ID shown on the card (or from the Nemo side panel setup card) and run in PowerShell:

```powershell
nemo extension allow <your-extension-id>
nemo web --show-token
```

4. Click the Nemo toolbar icon (or press `Alt+Shift+N`), paste the token, and click **Test & Connect**.

---

## Running Tests

```powershell
.\venv\Scripts\pytest.exe -v
```

Covers rate limiting (`<= 40` calls/60s & 429 backoff), split tool-call stream assembly, path/symlink escape rejection, URL allowlist & dangerous-click guards, credential-input blocking in `edit` mode, prompt-injection defense, context compaction, MCP `1.x`/`2.x` readonly tool filtering, SQLite sessions & audit log redaction, WebSocket token/`Origin`/approval flows, and Windows service/shim/tray components.

---

## License

[MIT](LICENSE)
