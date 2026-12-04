#!/usr/bin/env python3
"""Run a local model through agent.py on held-out tasks and score it like the teacher data.

    python3 scripts/eval_agent.py --model fabric-local:4b --n 30
    python3 scripts/eval_agent.py --teacher          # same tasks, scored from the recorded teacher transcripts

Scores per task: answered, used a tool, grounded (every command/API path/flag in the answer appears in a tool
output), and whether the answer had any such claims at all (a claim-free answer is trivially grounded).
Read-only: run_command uses --auto-deny.
"""
import argparse
import json
import random
import time
from pathlib import Path

from agent import Docs, run
from teach import TASKS, TRANSCRIPTS, claims, grounded

ROOT = Path(__file__).resolve().parent.parent


def score(messages):
    final = messages[-1]["content"] if messages[-1]["role"] == "assistant" else ""
    return {"answered": bool(final) and not final.startswith("Stopped"),
            "tools": sum(len(m.get("tool_calls") or []) for m in messages),
            "grounded": grounded(messages),
            "claims": len(claims(final))}


def sample(n, split="eval"):
    tasks = [json.loads(l) for l in TASKS.read_text().splitlines()]
    ev = [t for t in tasks if t["split"] == split]
    random.Random(11).shuffle(ev)  # fixed sample, so every model gets the same tasks
    return ev[:n] if n else ev


def summary(rows, label):
    n = len(rows)
    pct = lambda k: f"{100 * sum(bool(r[k]) for r in rows) / n:.0f}%"
    with_code = [r for r in rows if r["claims"]]
    g_code = sum(r["grounded"] for r in with_code)
    secs = [r["secs"] for r in rows if "secs" in r]
    print(f"{label}: n={n} answered={pct('answered')} used_tool={pct('tools')} grounded={pct('grounded')} "
          f"grounded_with_code={g_code}/{len(with_code)}" + (f" median_secs={sorted(secs)[len(secs)//2]:.0f}" if secs else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="fabric-local:4b")
    ap.add_argument("--n", type=int, default=30)
    ap.add_argument("--teacher", action="store_true")
    ap.add_argument("--embed-model", default="nomic-embed-text")
    ap.add_argument("--split", default="eval", help="eval = the v3 held-out tasks, eval2 = tasks added for v4")
    args = ap.parse_args()
    tasks = sample(args.n, args.split)

    if args.teacher:
        rec = {r["task"]: r for r in map(json.loads, TRANSCRIPTS.read_text().splitlines())}
        rows = [score(rec[t["task"]]["messages"]) for t in tasks if t["task"] in rec]
        return summary(rows, "teacher")

    out = ROOT / "out" / f"eval_agent_{args.model.replace(':', '_').replace('/', '_')}{'' if args.split == 'eval' else '_' + args.split}.jsonl"
    done = {json.loads(l)["task"] for l in out.read_text().splitlines()} if out.exists() else set()
    docs = Docs(args.embed_model)
    for t in tasks:
        if t["task"] in done:
            continue
        t0 = time.time()
        try:
            messages, _ = run(t["task"], "ollama", args.model, docs=docs, auto_deny=True, verbose=False)
            row = {**t, **score(messages), "secs": time.time() - t0, "messages": messages}
        except Exception as e:  # a crash counts as a failed task, not a lost run
            row = {**t, "answered": False, "tools": 0, "grounded": False, "claims": 0,
                   "secs": time.time() - t0, "error": str(e)}
        with out.open("a") as f:
            f.write(json.dumps(row) + "\n")
        print(f"{'ok ' if row['grounded'] and row['answered'] else 'BAD'} {row['secs']:5.0f}s tools={row['tools']} "
              f"{t['task'][:70]}", flush=True)
    rows = [json.loads(l) for l in out.read_text().splitlines()]
    keep = {t["task"] for t in tasks}
    summary([r for r in rows if r["task"] in keep], args.model)


if __name__ == "__main__":
    assert score([{"role": "user", "content": "q"}, {"role": "assistant", "content": ""}])["answered"] is False
    main()
