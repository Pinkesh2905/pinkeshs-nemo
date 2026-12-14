---
name: workspace-file-check
description: Inspect, summarize, or edit local files inside allowed workspace folders safely and quickly.
---

# Workspace File Check & Safe Editing

Use this skill when inspecting, summarizing, or modifying local files inside allowed workspace folders.

## Rules

1. Always use `.` for the current allowed root folder (never `/` or paths outside allowed roots).
2. Call `list_dir` first, then batch independent `read_file` calls in parallel in a single step to save round-trips and rate-limit budget.
3. For large files, pass `start_line` and `end_line` to `read_file` instead of reading everything repeatedly.
4. Do not re-read files you already read in the same turn.
5. Only use `write_file` or `run_command` in `edit` mode, and explain clearly why the edit or command is needed before the approval prompt appears.
6. Report only exact file paths, symbol names, and contents directly observed in tool outputs.
