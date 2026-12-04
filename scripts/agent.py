#!/usr/bin/env python3
"""Fabric / Power BI agent: a tool loop over the installed Fabric skills and read-only Fabric calls.

    python3 scripts/agent.py "List the items in workspace retail-demo-dev"
    python3 scripts/agent.py --backend openrouter --model deepseek/deepseek-v4.1-flash "..."   # teacher
    python3 scripts/agent.py --record out.jsonl --auto-deny "..."                             # no prompts, log transcript

The same loop serves the local model (Ollama) and the teacher (OpenRouter), so recorded teacher
transcripts have exactly the tools and format the local model will see at run time.
"""
import argparse
import hashlib
import json
import math
import os
import re
import shlex
import subprocess
import urllib.request
from pathlib import Path

from skills import PLUGIN_CACHE, doc_sections, load_skills

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache" / "section-embeddings.json"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")  # e.g. an SSH tunnel to a rented GPU
BACKENDS = {"ollama": (OLLAMA + "/v1/chat/completions", None),
            "openrouter": ("https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY")}
READ_WORDS = 500
CONTEXT_TOKENS = 5000  # compact older tool results above this (Qwen3-4B fits ~8k on a 4 GB GPU)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

SYSTEM = """You are a Microsoft Fabric and Power BI assistant. You work only from the installed Fabric skills and from Fabric itself.
How to work:
1. search_docs to find the skill section for the task, then read_doc to read it. Use grep_docs for an exact command, flag or API path.
2. run_command runs read-only fab or az rest GET commands against Fabric; use it to look things up (workspaces, items, definitions).
3. Answer with commands and code copied from what you read, and name the file they came from. Fill in real names and ids you looked up.
4. If the docs do not cover it, say so. Never invent commands, flags, API paths or column names.
Use at most 6 tool calls, then answer. Be brief.

SKILLS
{skills}"""


def tool(name, desc, **params):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "required": [k for k, v in params.items() if not v.pop("optional", False)],
        "properties": params}}}


TOOLS = [
    tool("search_docs", "Search all Fabric skill docs. Returns the best matching sections (skill, file, heading, preview).",
         query={"type": "string", "description": "what you need, in plain words"},
         skill={"type": "string", "description": "limit to one skill name", "optional": True}),
    tool("read_doc", "Read a skill doc: the given heading plus the parts of the file most relevant to the task (about 500 words).",
         path={"type": "string", "description": "file path from search_docs or grep_docs"},
         heading={"type": "string", "description": "heading to start at; omit for the top of the file", "optional": True}),
    tool("grep_docs", "Regex search over the skill docs. Returns matching lines as file:line: text.",
         pattern={"type": "string"},
         skill={"type": "string", "description": "limit to one skill name", "optional": True}),
    tool("run_command", "Run a read-only Fabric command: fab ls|get|exists|desc|pwd, fab api (GET), or az rest --method get.",
         command={"type": "string", "description": "the full command line"}),
]


class Docs:
    def __init__(self, embed_model):
        self.skills = {s["name"]: s for s in load_skills()}
        self.embed_model = embed_model
        self.secs = [(name, path, h, t) for name, s in self.skills.items() for path, h, t in doc_sections(s, 100_000)]
        self._vecs = None

    def vecs(self):
        if self._vecs is None:
            cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
            keys = [f"{p}#{h}#{hashlib.md5(t.encode()).hexdigest()}" for _, p, h, t in self.secs]
            todo = [i for i, k in enumerate(keys) if k not in cache]
            for i in range(0, len(todo), 64):
                batch = todo[i:i + 64]
                texts = [f"{self.secs[j][0]}: {self.secs[j][2]}\n{self.secs[j][3][:1500]}" for j in batch]
                for j, v in zip(batch, embed(texts, self.embed_model)):
                    cache[keys[j]] = v
            if todo:
                CACHE.parent.mkdir(exist_ok=True)
                CACHE.write_text(json.dumps({k: cache[k] for k in keys}))
            self._vecs = [cache[k] for k in keys]
        return self._vecs

    def rel(self, path):
        return str(Path(path).relative_to(PLUGIN_CACHE))

    def search_docs(self, query, skill=None):
        (q,) = embed([query], self.embed_model)
        qn = math.hypot(*q)
        scored = sorted(((sum(a * b for a, b in zip(q, v)) / (qn * math.hypot(*v)), i)
                         for i, v in enumerate(self.vecs()) if not skill or self.secs[i][0] == skill), reverse=True)
        out = []
        for _, i in scored[:5]:
            name, path, h, t = self.secs[i]
            preview = " ".join(t.split()[:40])
            out.append(f"skill: {name}\nfile: {self.rel(path)}\nheading: {h}\npreview: {preview}")
        return "\n\n".join(out) or "no matches"

    def resolve(self, path):
        p = (PLUGIN_CACHE / path).resolve()
        if not p.is_relative_to(PLUGIN_CACHE.resolve()) or not p.is_file():
            raise ValueError(f"not a skill doc: {path}")
        return p

    def read_doc(self, path, heading=None, focus=None):
        """The heading's section, then the file's sections most similar to focus (the task vector), ~READ_WORDS."""
        p = self.resolve(path)
        idx = [i for i, sec in enumerate(self.secs) if sec[1].resolve() == p]
        if not idx:
            return f"file: {self.rel(p)}\n\n" + " ".join(p.read_text().split(" ")[:READ_WORDS])
        key = (heading or "").strip("# ").lower()
        first = next((i for i in idx if key and self.secs[i][2].lower() == key), None)
        if first is None:
            first = next((i for i in idx if key and key in self.secs[i][2].lower()), idx[0])
        rest = [i for i in idx if i > first]  # without a task vector: read on from the heading
        if focus is not None:
            vecs, fn = self.vecs(), math.hypot(*focus)
            rest = sorted((i for i in idx if i != first),
                          key=lambda i: -sum(a * b for a, b in zip(focus, vecs[i])) / (fn * math.hypot(*vecs[i])))
        picked, words = [first], len(self.secs[first][3].split())
        for i in rest:
            if words >= READ_WORDS:
                break
            picked.append(i)
            words += len(self.secs[i][3].split())
        text = "\n\n".join(self.secs[i][3] for i in sorted(picked))
        return f"file: {self.rel(p)}\n\n" + text[:READ_WORDS * 12]

    def grep_docs(self, pattern, skill=None):
        try:
            rx = re.compile(pattern, re.I)
        except re.error:
            rx = re.compile(re.escape(pattern), re.I)
        roots = [self.skills[skill]["path"].parent] if skill in self.skills else [s["path"].parent for s in self.skills.values()]
        hits = []
        for root in roots:
            for f in sorted(root.rglob("*.md")):
                for n, line in enumerate(f.read_text().splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{self.rel(f)}:{n}: {line.strip()[:200]}")
                        if len(hits) >= 30:
                            return "\n".join(hits) + "\n(first 30 matches)"
        return "\n".join(hits) or "no matches"


FAB_READ = {"ls", "dir", "get", "exists", "desc", "pwd"}


def read_only(argv):
    """True only for commands that cannot change anything in Fabric."""
    if not argv:
        return False
    argv = [x for a in argv for x in (a.split("=", 1) if a.startswith("-") and "=" in a else [a])]
    if argv[0] == "fab" and len(argv) > 1:
        if argv[1] in FAB_READ:
            return True
        if argv[1] == "api":
            m = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("-X", "--method")), "get")
            return m.lower() == "get"
    if argv[:2] == ["az", "rest"]:
        m = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a in ("--method", "-m")), "get")
        return m.lower() == "get"
    return False


def run_command(command, auto_deny):
    try:
        argv = shlex.split(command)
    except ValueError as e:
        return f"could not parse command: {e}"
    if not argv or argv[0] not in ("fab", "az"):
        return "refused: only fab and az commands can run"
    if not read_only(argv):
        if auto_deny:
            return "refused: read-only mode. Give the user the command to run instead."
        if input(f"\nRun this command, which may change Fabric?\n  {command}\n[y/N] ").strip().lower() != "y":
            return "refused by the user"
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120)  # no shell: argv only
    except subprocess.TimeoutExpired:
        return "timed out after 120 s"
    out = (compact_json(r.stdout) + ("\n" + r.stderr if r.stderr.strip() else "")).strip()
    out = EMAIL.sub("<email>", out)
    return (f"exit {r.returncode}\n" + out[:4000] + ("\n(truncated)" if len(out) > 4000 else "")).strip()


def compact_json(text):
    try:
        return json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False)
    except ValueError:
        return text


def tokens(text):
    return len(text) // 4  # shortcut: rough estimate, good enough to pick when to compact


def compact(messages, budget=CONTEXT_TOKENS):
    """Copy of messages where older tool results become a stub plus their code blocks, oldest first,
    until the estimate fits budget. Results the latest assistant turn asked for are never touched."""
    out = [dict(m) for m in messages]
    last = max((i for i, m in enumerate(out) if m["role"] == "assistant"), default=-1)
    total = sum(tokens(m.get("content") or "") + tokens(json.dumps(m.get("tool_calls", ""))) for m in out)
    for i, m in enumerate(out[:last]):
        if total <= budget:
            break
        if m["role"] != "tool" or m["content"].startswith("[compacted"):
            continue
        head = m["content"].split("\n", 1)[0][:120]
        code = "\n".join(f"```{lang}\n{c}```" for lang, c in re.findall(r"```(\w*)\n(.*?)```", m["content"], re.S))
        new = f"[compacted: {head}. Prose removed; call the tool again if you need it.]" + (f"\n{code}" if code else "")
        if len(new) < len(m["content"]):
            total -= tokens(m["content"]) - tokens(new)
            out[i] = {**m, "content": new}
    return out


def post(url, body, key_env=None):
    headers = {"Content-Type": "application/json"}
    if key_env:
        headers["Authorization"] = "Bearer " + os.environ[key_env]
    req = urllib.request.Request(url, json.dumps(body).encode(), headers)
    # local model writes ~5 tok/s with 40% of it on CPU: a 2048-token final answer needs well over 600 s
    with urllib.request.urlopen(req, timeout=1800) as r:
        return json.loads(r.read())


def embed(texts, model):
    return post(OLLAMA + "/api/embed", {"model": model, "input": texts})["embeddings"]


def system_prompt(docs):
    lines = [f"- {n}: {' '.join(s['description'].split()[:18])}" for n, s in sorted(docs.skills.items())]
    return SYSTEM.format(skills="\n".join(lines))


def run(request, backend="ollama", model="fabric-local:4b", docs=None, auto_deny=False, max_steps=8,
        verbose=True, embed_model="nomic-embed-text"):
    """Returns (messages, cost_usd). messages are OpenAI chat format, ready to save as training data."""
    docs = docs or Docs(embed_model)
    url, key_env = BACKENDS[backend]
    messages = [{"role": "system", "content": system_prompt(docs)}, {"role": "user", "content": request}]
    cost = 0.0
    (focus,) = embed([request], docs.embed_model)
    for step in range(max_steps):
        body = {"model": model, "messages": compact(messages), "tools": TOOLS, "temperature": 0,
                "max_tokens": 2048}  # a runaway local reply otherwise runs into the 600 s request timeout
        if step == max_steps - 1:  # last step: answer with what has been read (some providers ignore tool_choice)
            messages.append({"role": "user", "content": "Tool limit reached. Answer now from what you have read."})
            body["tool_choice"] = "none"
        if backend == "openrouter":
            body["usage"] = {"include": True}
        r = post(url, body, key_env)
        cost += r.get("usage", {}).get("cost", 0) or 0
        msg = r["choices"][0]["message"]
        calls = [] if step == max_steps - 1 else (msg.get("tool_calls") or [])
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": [{"id": c["id"], "type": "function", "function": {
                             "name": c["function"]["name"], "arguments": c["function"]["arguments"]}} for c in calls]}
                            if calls else {})})
        if not calls:
            if verbose:
                print(msg.get("content") or "")
            return messages, cost
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
                if name == "run_command":
                    out = run_command(args["command"], auto_deny)
                elif name == "read_doc":
                    out = docs.read_doc(**args, focus=focus)
                elif name in ("search_docs", "grep_docs"):
                    out = getattr(docs, name)(**args)
                else:
                    out = f"unknown tool {name}"
            except Exception as e:  # tool errors go back to the model, which can retry
                out = f"error: {e}"
            if verbose:
                print(f"> {name} {c['function']['arguments']}\n  {out[:300]!r}")
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": out})
    messages.append({"role": "assistant", "content": "Stopped: too many steps."})
    return messages, cost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    ap.add_argument("--backend", choices=BACKENDS, default="ollama")
    ap.add_argument("--model", default="fabric-local:4b")
    ap.add_argument("--embed-model", default="nomic-embed-text")
    ap.add_argument("--auto-deny", action="store_true", help="refuse anything not read-only instead of asking")
    ap.add_argument("--record", help="append the transcript to this jsonl file")
    args = ap.parse_args()
    messages, cost = run(args.request, args.backend, args.model, auto_deny=args.auto_deny, embed_model=args.embed_model)
    if args.record:
        with open(args.record, "a") as f:
            f.write(json.dumps({"tools": TOOLS, "messages": messages}) + "\n")
    if cost:
        print(f"\n(cost ${cost:.4f})")


if __name__ == "__main__":
    assert read_only(["fab", "ls"]) and read_only(["az", "rest", "--url", "x"])
    assert not read_only(["fab", "rm", "x"]) and not read_only(["az", "rest", "--method", "post", "--url", "x"])
    assert not read_only(["fab", "api", "-X", "delete", "x"])
    big = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "", "tool_calls": []},
           {"role": "tool", "content": "file: a.md\n" + "word " * 30000 + "\n```bash\naz rest --method get\n```"},
           {"role": "assistant", "content": "", "tool_calls": []}, {"role": "tool", "content": "word " * 30000}]
    c = compact(big)
    assert c[2]["content"].startswith("[compacted: file: a.md") and "az rest --method get" in c[2]["content"]
    assert c[4] == big[4] and big[2]["content"].startswith("file: a.md")  # latest result kept, input untouched
    assert not read_only(["az", "rest", "--method=post", "--url", "x"]) and not read_only(["az", "rest", "-m", "PUT"])
    main()
