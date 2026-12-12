"""
Minimal local AI agent powered by NVIDIA Nemotron (build.nvidia.com).

Setup:
    pip install openai
    set NVIDIA_API_KEY=nvapi-xxxx        (Windows cmd)
    $env:NVIDIA_API_KEY="nvapi-xxxx"     (PowerShell)
    export NVIDIA_API_KEY=nvapi-xxxx     (Mac/Linux)

Run:
    python nemotron_agent.py
    python nemotron_agent.py --dir C:\\Projects\\myfolder
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from openai import OpenAI, RateLimitError

BASE_URL = "https://integrate.api.nvidia.com/v1"
# Check the exact slug on build.nvidia.com; it can change between releases.
MODEL = os.environ.get("NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
SHOW_THINKING = os.environ.get("SHOW_THINKING", "1") == "1"  # print reasoning in grey

RPM_LIMIT = 40
MIN_GAP = 60 / RPM_LIMIT + 0.1  # seconds between requests (stay under 40 RPM)
MAX_STEPS = 15                  # safety cap on tool-loop iterations per question

SYSTEM_PROMPT = (
    "You are a helpful personal assistant running on the user's laptop. "
    "Use the provided tools to inspect files and run commands when needed. "
    "Be concise. Only use a tool when it is actually needed."
)

client = OpenAI(base_url=BASE_URL, api_key=os.environ["NVIDIA_API_KEY"])
_last_call = 0.0
WORKDIR = Path.cwd()


# ---------- rate limiting ----------
def throttle():
    global _last_call
    wait = MIN_GAP - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()


def consume(stream):
    """Read a streamed response: print reasoning/answer live, collect tool calls."""
    content = ""
    calls = {}  # index -> {"id", "name", "arguments"}
    in_reasoning = False
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta

        reasoning = getattr(delta, "reasoning_content", None)
        if reasoning and SHOW_THINKING:
            if not in_reasoning:
                print("\033[2m", end="")  # grey
                in_reasoning = True
            print(reasoning, end="", flush=True)

        if delta.content:
            if in_reasoning:
                print("\033[0m\n", end="")
                in_reasoning = False
            content += delta.content
            print(delta.content, end="", flush=True)

        for tc in delta.tool_calls or []:
            c = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
            if tc.id:
                c["id"] = tc.id
            if tc.function:
                if tc.function.name:
                    c["name"] += tc.function.name
                if tc.function.arguments:
                    c["arguments"] += tc.function.arguments
    if in_reasoning:
        print("\033[0m", end="")
    if content:
        print()
    return content, [calls[i] for i in sorted(calls)]


def chat(messages, tools):
    """One streamed model call with throttling and 429 retry/backoff."""
    delay = 5
    for _ in range(5):
        throttle()
        try:
            stream = client.chat.completions.create(
                model=MODEL,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=1,
                top_p=0.95,
                max_tokens=16384,
                extra_body={
                    "chat_template_kwargs": {"enable_thinking": True},
                    "reasoning_budget": 16384,
                },
                stream=True,
            )
            return consume(stream)
        except RateLimitError:
            print(f"[rate limited, waiting {delay}s]")
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("Still rate limited after retries")


# ---------- tools ----------
def safe_path(p: str) -> Path:
    path = (WORKDIR / p).resolve()
    if WORKDIR not in path.parents and path != WORKDIR:
        raise ValueError("Path is outside the working folder")
    return path


def list_dir(path: str = ".") -> str:
    p = safe_path(path)
    return "\n".join(
        f"{'[dir] ' if c.is_dir() else ''}{c.name}" for c in sorted(p.iterdir())
    )[:4000]


def read_file(path: str) -> str:
    return safe_path(path).read_text(encoding="utf-8", errors="replace")[:8000]


def write_file(path: str, content: str) -> str:
    if input(f"Allow writing to {path}? [y/N] ").strip().lower() != "y":
        return "User denied the write."
    p = safe_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Wrote {len(content)} chars to {path}"


def run_command(command: str) -> str:
    if input(f"Allow running: {command} ? [y/N] ").strip().lower() != "y":
        return "User denied the command."
    r = subprocess.run(
        command, shell=True, cwd=WORKDIR, capture_output=True, text=True, timeout=60
    )
    return (r.stdout + r.stderr)[:4000] or "(no output)"


FUNCS = {
    "list_dir": list_dir,
    "read_file": read_file,
    "write_file": write_file,
    "run_command": run_command,
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files in a folder inside the working directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file inside the working directory.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a text file (asks the user first).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a shell command in the working directory (asks the user first).",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
]


# ---------- agent loop ----------
def run_turn(messages):
    for _ in range(MAX_STEPS):
        content, calls = chat(messages, TOOLS)

        assistant = {"role": "assistant", "content": content}
        if calls:
            assistant["tool_calls"] = [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {"name": c["name"], "arguments": c["arguments"]},
                }
                for c in calls
            ]
        messages.append(assistant)

        if not calls:
            print()
            return

        for c in calls:
            try:
                args = json.loads(c["arguments"] or "{}")
                result = FUNCS[c["name"]](**args)
            except Exception as e:  # report errors back to the model
                result = f"Error: {e}"
            print(f"[tool] {c['name']}({c['arguments']}) -> {str(result)[:80]!r}")
            messages.append(
                {"role": "tool", "tool_call_id": c["id"], "content": str(result)}
            )
    print("Stopped: hit max steps for this question.")


def main():
    global WORKDIR
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=".", help="folder the agent may access")
    WORKDIR = Path(ap.parse_args().dir).resolve()
    print(f"Model: {MODEL}\nWorking folder: {WORKDIR}\nType 'exit' to quit.\n")

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    while True:
        try:
            q = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in {"exit", "quit"}:
            break
        if not q:
            continue
        messages.append({"role": "user", "content": q})
        run_turn(messages)


if __name__ == "__main__":
    if "NVIDIA_API_KEY" not in os.environ:
        sys.exit("Set the NVIDIA_API_KEY environment variable first.")
    main()
