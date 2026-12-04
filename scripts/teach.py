#!/usr/bin/env python3
"""Teacher data for the agent: write tasks, then record a teacher model doing them through agent.py.

    python3 scripts/teach.py tasks  --per-skill 20          # data/agent_tasks.jsonl
    python3 scripts/teach.py record --budget 6              # data/agent_transcripts.jsonl (resumable)
    python3 scripts/teach.py build                          # data/train_v3.jsonl = processed transcripts + data/train.jsonl

Recording is read-only (agent.py --auto-deny) and only keeps transcripts whose commands and API paths
appear in what the teacher actually read, so the local model learns to copy, not to invent.
"""
import argparse
import json
import random
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent import TOOLS, Docs, compact, compact_json, embed, post, run
from build_extra import HOLDOUT_SKILLS
from skills import doc_sections

ROOT = Path(__file__).resolve().parent.parent
TASKS = ROOT / "data" / "agent_tasks.jsonl"
TRANSCRIPTS = ROOT / "data" / "agent_transcripts.jsonl"
TEACHER = "deepseek/deepseek-v4.1-flash"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
WORKSPACE = "retail-demo-dev"  # read-only lookups only; never prod

TASK_PROMPT = """You write realistic requests that a data engineer or Power BI developer would type to an assistant.
The assistant has the Microsoft Fabric skill "{name}": {desc}
Its documentation covers these topics:
{headings}

Write {n} different requests this skill answers.{avoid} Mix: how-to questions, "give me the command/script for", troubleshooting,
"explain/compare" questions, and ({live} of them) requests to look something up in the Fabric workspace "{ws}"
(it has lakehouse retail_lh, notebooks nb_bronze_setup nb_silver nb_gold, pipelines pl_master pl_bronze_load,
semantic model sm_retail, reports rpt_retail rpt_retail_analytics). Use concrete names. One sentence each.
Return only a JSON list of strings."""

LIVE = [f"List all items in the {WORKSPACE} workspace.",
        f"What notebooks are in {WORKSPACE}?",
        f"Show me the definition of the pipeline pl_master in {WORKSPACE}.",
        f"Which tables does the semantic model sm_retail in {WORKSPACE} have?",
        f"List the measures in the semantic model sm_retail in {WORKSPACE}.",
        f"Get the workspace id of {WORKSPACE}.",
        f"What is the SQL endpoint connection string for retail_lh in {WORKSPACE}?",
        f"Show the code of notebook nb_silver in {WORKSPACE}.",
        f"Which semantic model does report rpt_retail in {WORKSPACE} use?",
        f"List the tables in the lakehouse retail_lh in {WORKSPACE}.",
        "Which workspaces can I access?",
        f"Is there a deployment pipeline for the retail-demo workspaces?",
        f"What activities does pipeline pl_bronze_load in {WORKSPACE} run?",
        f"Show the relationships in the semantic model sm_retail in {WORKSPACE}.",
        f"Does {WORKSPACE} have Git integration connected?"]


def chat(prompt):
    r = post(OPENROUTER, {"model": TEACHER, "temperature": 0.9, "usage": {"include": True},
                          "messages": [{"role": "user", "content": prompt}]}, "OPENROUTER_API_KEY")
    return r["choices"][0]["message"]["content"], r.get("usage", {}).get("cost", 0) or 0


def make_tasks(args):
    docs = Docs(args.embed_model)
    rng = random.Random(7 if not args.append else 8)
    old = [json.loads(l) for l in TASKS.read_text().splitlines()] if args.append else []
    out, cost = [], 0.0
    for name, s in sorted(docs.skills.items()):
        heads = sorted({h for _, h, _ in doc_sections(s, 100_000)})
        rng.shuffle(heads)
        text, c = chat(TASK_PROMPT.format(name=name, desc=" ".join(s["description"].split()[:60]), n=args.per_skill,
                                          headings="\n".join(f"- {h}" for h in heads[:80]), live=args.per_skill // 5,
                                          ws=WORKSPACE, avoid=avoid(old, name)))
        cost += c
        m = re.search(r"\[.*\]", text, re.S)
        asks = [a for a in json.loads(m.group(0)) if isinstance(a, str)] if m else []
        split = args.eval_split if name in HOLDOUT_SKILLS else None
        for a in asks:
            out.append({"task": a.strip(), "skill": name, "kind": "live" if WORKSPACE in a else "docs",
                        "split": split or (args.eval_split if rng.random() < 0.08 else "train")})
        print(f"{name}: {len(asks)} tasks  (${cost:.3f})")
    if not args.append:
        out += [{"task": t, "skill": "", "kind": "live", "split": "train"} for t in LIVE]
    seen = {t["task"] for t in old}
    out = old + [t for t in out if t["task"] not in seen]
    TASKS.write_text("".join(json.dumps(t) + "\n" for t in out))
    print(f"{len(out)} tasks -> {TASKS}  cost ${cost:.3f}")


def avoid(old, name):
    asked = [t["task"] for t in old if t["skill"] == name]
    if not asked:
        return ""
    return ("\nThese were already asked; do not repeat or reword them, cover different topics:\n"
            + "\n".join(f"- {a}" for a in asked))


def norm(text):
    """API paths and fab/az command heads with ids, $VARS and <placeholders> wildcarded."""
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "*", text, flags=re.I)
    text = re.sub(r"\$\{?\w+\}?|<[^>\s]+>|\{[^}\s]+\}", "*", text)
    return text


def claims(answer):
    """Things in the answer's code that must have come from the docs or Fabric."""
    code = "\n".join(re.findall(r"```\w*\n(.*?)```", answer, re.S))
    paths = set(re.findall(r"/v1(?:\.0)?/[\w*/.\-{}$<>]+", norm(code)))
    heads = set(re.findall(r"^\s*((?:fab|az)(?: [a-z][\w-]*){1,2})", code, re.M))
    flags = set(re.findall(r"(?<![\w-])(--[a-z][\w-]+)", code))
    return {p.rstrip("/.") for p in paths} | heads | flags


def grounded(messages):
    """Final answer exists, read at least one doc or ran a command, and every claim appears in a tool output."""
    final = messages[-1]["content"] if messages[-1]["role"] == "assistant" else ""
    tool_text = norm("\n".join(m["content"] for m in messages if m["role"] == "tool"))
    used = [c["function"]["name"] for m in messages for c in m.get("tool_calls", [])]
    if not final or final.startswith("Stopped") or not used:
        return False
    tool_flat = re.sub(r"\s+", " ", tool_text)
    return all(re.sub(r"\s+", " ", c) in tool_flat for c in claims(final))


def record(args):
    tasks = [json.loads(l) for l in TASKS.read_text().splitlines()]
    done = {json.loads(l)["task"] for l in TRANSCRIPTS.read_text().splitlines()} if TRANSCRIPTS.exists() else set()
    todo = [t for t in tasks if t["task"] not in done][: args.limit or None]
    docs = Docs(args.embed_model)
    docs.vecs()
    lock, spent = threading.Lock(), [0.0]
    print(f"{len(todo)} to record, {len(done)} already done")

    def one(t):
        if spent[0] >= args.budget:
            return
        try:
            messages, cost = run(t["task"], "openrouter", args.teacher, docs=docs, auto_deny=True, verbose=False)
        except Exception as e:
            print(f"FAIL {t['task'][:60]}: {e}")
            return
        ok = grounded(messages)
        with lock:
            spent[0] += cost
            with TRANSCRIPTS.open("a") as f:
                f.write(json.dumps({**t, "cost": cost, "grounded": ok, "tools": TOOLS, "messages": messages}) + "\n")
            print(f"{'ok ' if ok else 'BAD'} ${spent[0]:.3f} {len(messages):2d} msgs  {t['task'][:70]}")

    with ThreadPoolExecutor(args.workers) as ex:
        list(ex.map(one, todo))
    print(f"spent ${spent[0]:.3f}")


def reprocess(t, docs):
    """Re-shape a transcript as agent.py produces it now: focused read_doc, compact JSON, compacted history."""
    msgs = [dict(m) for m in t["messages"]]
    calls = {c["id"]: c["function"] for m in msgs for c in m.get("tool_calls", [])}
    (focus,) = embed([t["task"]], docs.embed_model)
    for m in msgs:
        if m["role"] != "tool":
            continue
        fn = calls.get(m["tool_call_id"], {})
        args = json.loads(fn.get("arguments") or "{}")
        if fn.get("name") == "read_doc":
            try:
                m["content"] = docs.read_doc(**args, focus=focus)
            except Exception as e:
                m["content"] = f"error: {e}"
        elif fn.get("name") == "run_command" and m["content"].startswith("exit "):
            head, _, body = m["content"].partition("\n")
            m["content"] = f"{head}\n{compact_json(body)}"
    return compact(msgs[:-1]) + msgs[-1:]  # what the final call saw, plus the answer


def build(args):
    docs = Docs(args.embed_model)
    rows = [json.loads(l) for l in TRANSCRIPTS.read_text().splitlines()]
    out, stats = [], {"in": 0, "kept": 0, "lost_grounding": 0}
    for t in rows:
        if t["split"] != "train" or not t["grounded"]:
            continue
        stats["in"] += 1
        msgs = reprocess(t, docs)
        if not grounded(msgs):
            stats["lost_grounding"] += 1
            continue
        out.append({"tools": TOOLS, "messages": msgs})
    stats["kept"] = len(out)
    old = (ROOT / "data" / "train.jsonl").read_text().splitlines()
    (ROOT / "data" / args.out).write_text("".join(json.dumps(r) + "\n" for r in out) + "\n".join(old) + "\n")
    print(stats, f"+ {len(old)} earlier sql/dax/skill rows -> data/{args.out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["tasks", "record", "build"])
    ap.add_argument("--per-skill", type=int, default=20)
    ap.add_argument("--budget", type=float, default=6.0, help="USD cap for this record run")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--teacher", default=TEACHER)
    ap.add_argument("--embed-model", default="nomic-embed-text")
    ap.add_argument("--append", action="store_true", help="tasks: add new tasks to the existing file, avoiding repeats")
    ap.add_argument("--eval-split", default="eval", help="tasks: split name for new held-out tasks")
    ap.add_argument("--out", default="train_v3.jsonl", help="build: output file in data/")
    args = ap.parse_args()
    {"tasks": make_tasks, "record": record, "build": build}[args.cmd](args)


if __name__ == "__main__":
    ok = [{"role": "user", "content": "q"},
          {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_doc"}}]},
          {"role": "tool", "content": "az rest --method get --url https://api.fabric.microsoft.com/v1/workspaces/$WS_ID/dataflows"},
          {"role": "assistant", "content": "```bash\naz rest --method get --url https://api.fabric.microsoft.com/v1/workspaces/1b2c3d4e-0000-0000-0000-000000000000/dataflows\n```"}]
    assert grounded(ok)
    bad = ok[:3] + [{"role": "assistant", "content": "```bash\naz rest --method get --url https://api.fabric.microsoft.com/v1/workspaces/x/dataflowz\n```"}]
    assert not grounded(bad)
    main()
