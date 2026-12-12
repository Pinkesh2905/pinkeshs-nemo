"""Markdown skills index, frontmatter parsing, hot-reload, and load_skill tool."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nemo.tools.builtin import ToolSpec


@dataclass
class SkillEntry:
    """Loaded markdown skill metadata and content."""

    name: str
    description: str
    path: Path
    body: str


def _parse_skill_markdown(path: Path, raw_text: str) -> SkillEntry:
    lines = raw_text.splitlines()
    name = path.stem
    description = ""
    body_start = 0

    if lines and lines[0].strip() == "---":
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                fm_lines = lines[1:idx]
                for fm_line in fm_lines:
                    if ":" not in fm_line:
                        continue
                    k, v = fm_line.split(":", 1)
                    k = k.strip().lower()
                    v = v.strip().strip("\"'")
                    if k == "name" and v:
                        name = v
                    elif k == "description" and v:
                        description = v
                body_start = idx + 1
                break

    body = "\n".join(lines[body_start:]).strip()
    if not description:
        description = _infer_description(body)
    return SkillEntry(name=name, description=description, path=path, body=body)


def _infer_description(body: str, max_len: int = 160) -> str:
    heading_fallback = ""
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line == "---":
            continue
        if line.startswith("#"):
            if not heading_fallback:
                heading_fallback = line.lstrip("#").strip()
            continue
        cleaned = line.replace("**", "").strip()
        if len(cleaned) > max_len:
            return cleaned[: max_len - 3].rstrip() + "..."
        return cleaned
    return heading_fallback or "Markdown skill instructions"


class SkillRegistry:
    """Hot-reloading registry of markdown skill files."""

    def __init__(self, dirs: list[Path]) -> None:
        self.dirs = [d.expanduser() for d in dirs]
        self._snapshot: tuple[tuple[str, int], ...] = ()
        self._skills: dict[str, SkillEntry] = {}

    def _current_snapshot(self) -> tuple[tuple[str, int], ...]:
        items: list[tuple[str, int]] = []
        for directory in self.dirs:
            try:
                if not directory.is_dir():
                    continue
                files = sorted(directory.glob("*.md"))
            except OSError:
                continue
            for md_file in files:
                try:
                    mtime = md_file.stat().st_mtime_ns
                    items.append((str(md_file.resolve()), mtime))
                except OSError:
                    continue
        return tuple(items)

    def reload_if_changed(self) -> bool:
        """Reload skills from disk if any file was added, modified, or removed."""
        snap = self._current_snapshot()
        if snap == self._snapshot and self._skills:
            return False

        loaded: dict[str, SkillEntry] = {}
        for directory in self.dirs:
            try:
                if not directory.is_dir():
                    continue
                files = sorted(directory.glob("*.md"))
            except OSError:
                continue
            for md_file in files:
                try:
                    raw = md_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                entry = _parse_skill_markdown(md_file.resolve(), raw)
                loaded[entry.name] = entry

        self._snapshot = snap
        self._skills = loaded
        return True

    def list_skills(self) -> list[SkillEntry]:
        """Return all currently available skills sorted by name."""
        self.reload_if_changed()
        return [self._skills[k] for k in sorted(self._skills)]

    def get_skill(self, name: str) -> SkillEntry | None:
        """Look up a skill by exact name (case-insensitive fallback)."""
        self.reload_if_changed()
        if name in self._skills:
            return self._skills[name]
        lowered = name.strip().lower()
        for key, entry in self._skills.items():
            if key.lower() == lowered:
                return entry
        return None

    def render_index(self) -> str:
        """Render compact skill index for the system prompt."""
        skills = self.list_skills()
        if not skills:
            return "(no skills loaded)"
        return "\n".join(f"- {s.name}: {s.description}" for s in skills)


def build_load_skill_tool(registry: SkillRegistry) -> ToolSpec:
    """Create the read-only load_skill(name) tool bound to a SkillRegistry."""

    async def load_skill(args: dict[str, Any]) -> str:
        name = str(args.get("name", "")).strip()
        if not name:
            available = ", ".join(s.name for s in registry.list_skills()) or "none"
            return f"Error: 'name' is required. Available skills: {available}."
        entry = registry.get_skill(name)
        if entry is None:
            available = ", ".join(s.name for s in registry.list_skills()) or "none"
            return f"Error: skill {name!r} not found. Available skills: {available}."
        return entry.body

    return ToolSpec(
        name="load_skill",
        description=(
            "Load the full markdown instructions for a named skill from the skill index. "
            "Call this before starting a procedure covered by a skill."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Exact skill name from the skill index.",
                }
            },
            "required": ["name"],
        },
        is_write=False,
        handler=load_skill,
    )
