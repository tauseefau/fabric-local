"""Ask a bigger model when a check fails: FL_ESCALATE is any shell command that reads a prompt on stdin and prints
an answer, e.g.

    export FL_ESCALATE='claude -p --tools "" --strict-mcp-config --setting-sources ""'   # Claude Code login
    export FL_ESCALATE='ollama run qwen3:32b'                                             # bigger local model

Unset: no escalation, nothing leaves this PC. Every send is logged locally so it can be shown and audited.
"""
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path


def target():
    return os.environ.get("FL_ESCALATE") or None


def is_local(cmd):
    """True for an Ollama model on this machine: no masking needed."""
    return cmd.split(None, 1)[0] == "ollama" if cmd.strip() else False


def ask(prompt):
    """The answer of the FL_ESCALATE command, or None if unset or it failed. Runs in an empty folder, so a
    tool-using CLI can't see project files."""
    cmd = target()
    if not cmd:
        return None
    with tempfile.TemporaryDirectory() as empty:
        try:
            r = subprocess.run(cmd, shell=True, input=prompt, capture_output=True, text=True, cwd=empty, timeout=300)
        except subprocess.TimeoutExpired:
            return None
    return r.stdout if r.returncode == 0 else None


def log(record):
    """Append one escalation to the local log (never uploaded)."""
    d = Path(os.environ.get("FL_LOG_DIR") or Path.home() / ".fabric-local" / "log")
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "escalations.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}) + "\n")
