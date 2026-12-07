"""Ask a bigger model when a check fails: FL_ESCALATE is any shell command that reads a prompt on stdin and prints
an answer, e.g.

    export FL_ESCALATE='claude -p --tools "" --strict-mcp-config --setting-sources ""'   # Claude Code login
    export FL_ESCALATE='ollama run qwen3:32b'                                             # bigger local model

Unset: no escalation, nothing leaves this PC. Every send is logged locally so it can be shown and audited.
"""
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def target():
    return os.environ.get("FL_ESCALATE") or None


def is_local(cmd):
    """True only for a plain `ollama run <model>` served on this machine: then no masking is needed."""
    host = os.environ.get("OLLAMA_HOST", "")
    if host and not re.match(r"^(https?://)?(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:\d+)?/?$", host):
        return False
    return bool(re.fullmatch(r"ollama run [\w./-]+(:[\w.-]+)?", cmd.strip())) and "cloud" not in cmd


def ask(prompt):
    """The answer of the FL_ESCALATE command, or None if unset or it failed. Runs in an empty folder, so a
    tool-using CLI can't see project files."""
    cmd = target()
    if not cmd:
        return None
    with tempfile.TemporaryDirectory() as empty:
        proc = subprocess.Popen(cmd, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", cwd=empty, start_new_session=True)
        try:
            out, _ = proc.communicate(prompt, timeout=300)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)  # the whole group: a grandchild can hold the pipes open
            proc.communicate()
            return None
    return out if proc.returncode == 0 else None


def log(record):
    """Append one escalation to the local log (never uploaded)."""
    d = Path(os.environ.get("FL_LOG_DIR") or Path.home() / ".fabric-local" / "log")
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "escalations.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **record}) + "\n")
