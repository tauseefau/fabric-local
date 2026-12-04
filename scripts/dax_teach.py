#!/usr/bin/env python3
"""DAX training rows checked against a real semantic model.

    python3 scripts/dax_teach.py requests   # data/dax_requests.jsonl  (teacher writes user requests per category)
    python3 scripts/dax_teach.py answers    # data/dax_answers.jsonl   (teacher answers; each answer runs on the model; a judge model checks it)
    python3 scripts/dax_teach.py rejudge    # judge every row that ran again (after changing the judge)
    python3 scripts/dax_teach.py build      # data/train_dax.jsonl     (rows that ran and were judged correct, train split only)
    python3 scripts/dax_teach.py eval --model fabric-local:4b-v4-gpu   # score an Ollama model on the held-out requests

Rows use the ask.py --dax format: {"system", "user", "assistant"}. The schema comes from the live model (pbi.py).
A row is kept only if the DAX executes without error on the model, returns at least one non-blank value, and
the judge model says it computes what the request asked for. (TypeSafe Jev was tried as the judge first: on known
good and bad measures its scores overlapped, so it could not separate them.)
"""
import argparse
import json
import time
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pbi  # noqa: E402
from agent import post  # noqa: E402
from build_extra import DAX_SYSTEM  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REQUESTS, ANSWERS, OUT = (ROOT / "data" / f for f in ("dax_requests.jsonl", "dax_answers.jsonl", "train_dax.jsonl"))
TEACHER = "deepseek/deepseek-v4.1-flash"
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
WORKSPACE, MODEL = "retail-demo-dev", "sm_retail"

CATEGORIES = {  # what demos and simple use need most; counts are requests asked for, before checks drop some
    "basic totals, counts and distinct counts": 20,
    "averages per order, per customer, per product or per day": 20,
    "percent of total, share of category or territory, ratios between measures": 30,
    "time intelligence: YTD, QTD, MTD, previous year, previous month, fiscal year (the fiscal year ends 30 June)": 30,
    "year-over-year and month-over-month change and growth %": 25,
    "running totals, rolling 3 and 12 months, moving averages": 30,
    "ranking with RANKX and top-N measures that work in a table visual": 30,
    "measures filtered to a channel, country, category, promotion or price band with CALCULATE": 25,
    "conditional logic with IF and SWITCH: flags, bands, targets and thresholds": 20,
    "customer analysis: new vs returning customers, repeat buyers, customers with no sales": 20,
    "DAX queries that show or list results (EVALUATE with SUMMARIZECOLUMNS, TOPN, filters)": 30,
}

REQUEST_PROMPT = """You write requests that a Power BI developer types to a DAX assistant.
The semantic model is a retail sales star schema:
{schema}
Write {n} different requests in this category: {category}.
Use the business words a user would say (sales, orders, territory, product category, promotion), not always the exact
column names. Vary the wording and difficulty. One request per line, no numbering, no extra text."""

JUDGE_MODEL = "anthropic/claude-sonnet-5.5"  # agreed with hand labels on 10/10 known good and bad measures
JUDGE_PROMPT = """You review DAX written for a Power BI semantic model. Decide whether the DAX correctly does what the request asks.
A measure is placed in a visual whose rows supply the grouping, so "by month" or "for each territory" is met by a measure
that is right for one month or territory. A DAX query (EVALUATE) must group by those fields itself.
Judge the logic, not style or naming. Existing measures listed in the schema may be reused.

SCHEMA
{schema}

REQUEST
{request}

DAX
{dax}

Reply with JSON only: {{"correct": true or false, "reason": "<one short sentence>"}}"""


def chat(prompt, temperature=0.7):
    r = post(OPENROUTER, {"model": TEACHER, "temperature": temperature, "usage": {"include": True},
                          "messages": [{"role": "user", "content": prompt}]}, "OPENROUTER_API_KEY")
    return r["choices"][0]["message"]["content"], r.get("usage", {}).get("cost", 0) or 0


def load_schema():
    w, s = pbi.ids(WORKSPACE, MODEL)
    return w, s, pbi.schema(pbi.definition(w, s))


def table_lines(sch):
    return "\n".join(f"- {t['table']}(" + ", ".join(f"{c['name']}: {c['type']}" for c in t["columns"]) + ")"
                     for t in sch["tables"])


def dax_system(sch, measures):
    return DAX_SYSTEM.format(tables=table_lines(sch), measures="\n".join(f"- [{m}]" for m in measures) or "(none)")


def make_requests(args):
    _, _, sch = load_schema()
    rng, out, cost = random.Random(5), [], 0.0
    for cat, n in CATEGORIES.items():
        text, c = chat(REQUEST_PROMPT.format(schema=table_lines(sch), n=n, category=cat), 0.9)
        cost += c
        lines = [re.sub(r"^\s*[-*\d.)]+\s*", "", l).strip() for l in text.splitlines()]
        for l in [l for l in lines if len(l) > 12][:n]:
            out.append({"request": l, "category": cat, "split": "eval" if rng.random() < 0.12 else "train"})
        print(f"{cat[:50]:50s} {len(lines):3d}  ${cost:.3f}")
    REQUESTS.write_text("".join(json.dumps(r) + "\n" for r in out))
    print(f"{len(out)} requests -> {REQUESTS}  (${cost:.3f})")


def extract(answer):
    m = re.search(r"```(?:dax)?\s*\n(.*?)```", answer, re.S)
    dax = m.group(1).strip() if m else ""
    return re.sub(r"^\[([^\]\n]+)\]\s*=", r"\1 =", dax)  # "[Name] = ..." is not a valid measure definition


def check_query(dax):
    """The DAX to execute: a query runs as is; a measure `Name = expr` is evaluated by year."""
    if re.match(r"^\s*(DEFINE|EVALUATE)\b", dax, re.I):
        return dax
    m = re.match(r"^\s*([^=\n]+?)\s*=\s*(.+)$", dax, re.S)
    if not m:
        return None
    return f"DEFINE MEASURE 'Sales'[__check] = {m.group(2)}\nEVALUATE SUMMARIZECOLUMNS('Date'[Year], \"v\", [__check])"


def run_check(ws, sm, dax):
    q = check_query(dax)
    if not q:
        return False, "not a measure or query"
    ok, rows = pbi.query(ws, sm, q)
    if not ok:
        return False, rows
    if not rows or all(all(v is None for k, v in r.items() if not k.startswith("'Date'")) for r in rows):
        return False, "no non-blank values"
    return True, f"{len(rows)} rows"


def judge_schema(sch):
    return table_lines(sch) + "\nMEASURES\n" + "\n".join(f"- [{m['name']}] = {m['expression']}" for m in sch["measures"])


def judge(request, dax, schema_text):
    """(1.0 or 0.0, {"reason", "cost"}): does the DAX do what was asked, per the judge model."""
    r = post(OPENROUTER, {"model": JUDGE_MODEL, "temperature": 0, "usage": {"include": True}, "messages": [
        {"role": "user", "content": JUDGE_PROMPT.format(schema=schema_text, request=request, dax=dax)}]}, "OPENROUTER_API_KEY")
    txt = r["choices"][0]["message"]["content"]
    v = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
    return (1.0 if v["correct"] is True else 0.0), {"reason": v.get("reason", ""), "cost": r.get("usage", {}).get("cost", 0) or 0}


def answers(args):
    ws, sm, sch = load_schema()
    all_measures = [m["name"] for m in sch["measures"]]
    reqs = [json.loads(l) for l in REQUESTS.read_text().splitlines()]
    done = {json.loads(l)["request"] for l in ANSWERS.read_text().splitlines()} if ANSWERS.exists() else set()
    todo = [r for r in reqs if r["request"] not in done][: args.limit or None]
    rng = random.Random(9)
    spent = [0.0]
    print(f"{len(todo)} to answer")

    def one(r):
        # vary which existing measures the prompt lists, so the model learns to use them when given and write them when not
        measures = sorted(rng.sample(all_measures, rng.randint(0, len(all_measures))))
        system = dax_system(sch, measures)
        try:
            text, cost = chat(system + "\n\nREQUEST\n" + r["request"], 0.2)
            dax = extract(text)
            ran, detail = run_check(ws, sm, dax) if dax else (False, "no dax block")
            p, usage = judge(r["request"], dax, judge_schema(sch)) if ran else (None, {})
        except Exception as e:  # a failed call is an error, never a "no"
            print(f"FAIL {r['request'][:60]}: {e}")
            return None
        spent[0] += cost
        row = {**r, "system": system, "dax": dax, "ran": ran, "detail": str(detail)[:300], "judge": p,
               "judge_reason": usage.get("reason", ""), "cost": cost + usage.get("cost", 0)}
        print(f"{'ok ' if ran and p and p >= args.min_judge else 'BAD'} run={ran!s:5} judge={p if p is None else round(p, 2)}"
              f"  ${spent[0]:.3f}  {r['request'][:60]}")
        return row

    with ThreadPoolExecutor(args.workers) as ex, ANSWERS.open("a") as f:
        for row in ex.map(one, todo):
            if row:
                f.write(json.dumps(row) + "\n")
                f.flush()
    rows = [json.loads(l) for l in ANSWERS.read_text().splitlines()]
    print(f"teacher ${spent[0]:.3f}; all rows ${sum(r['cost'] for r in rows):.3f} (teacher + judge)")


def rejudge(args):
    """Judge again every row that ran (rows from an earlier judge keep their DAX and run result)."""
    _, _, sch = load_schema()
    schema_text = judge_schema(sch)
    rows = [json.loads(l) for l in ANSWERS.read_text().splitlines()]

    def one(r):
        if not r["ran"]:
            return r
        try:
            p, info = judge(r["request"], r["dax"], schema_text)
        except Exception as e:  # a failed call is an error, never a "no"
            print(f"FAIL {r['request'][:60]}: {e}")
            return {**r, "judge": None, "judge_reason": f"judge error: {e}"}
        return {**r, "judge": p, "judge_reason": info["reason"], "cost": r.get("cost", 0) + info["cost"]}

    with ThreadPoolExecutor(args.workers) as ex:
        rows = list(ex.map(one, rows))
    ANSWERS.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"rejudged: {sum(r['judge'] == 1.0 for r in rows)} correct of {sum(r['ran'] for r in rows)} that ran")


def build(args):
    rows = [json.loads(l) for l in ANSWERS.read_text().splitlines()]
    keep = [r for r in rows if r["split"] == "train" and r["ran"] and (r["judge"] or 0) >= args.min_judge]
    OUT.write_text("".join(json.dumps({"system": r["system"], "user": r["request"],
                                       "assistant": f"```dax\n{r['dax']}\n```"}) + "\n" for r in keep))
    ran = sum(r["ran"] for r in rows)
    print(f"{len(rows)} answered, {ran} ran on {MODEL}, {len(keep)} train rows kept (judge >= {args.min_judge}) -> {OUT}")


def evaluate(args):
    """Score an Ollama model on the held-out requests: runs on the model, and the judge model says it is correct."""
    from agent import OLLAMA
    ws, sm, sch = load_schema()
    system = dax_system(sch, [m["name"] for m in sch["measures"]])
    reqs = [json.loads(l) for l in REQUESTS.read_text().splitlines()]
    ev = [r for r in reqs if r["split"] == "eval"]
    out = ROOT / "out" / f"eval_dax_{args.model.replace(':', '_').replace('/', '_')}.jsonl"
    rows, tin, tout = [], 0, 0
    for r in ev:
        body = {"model": args.model, "temperature": 0, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": r["request"]}]}
        for attempt in range(3):  # Ollama returns 500 now and then while the GPU is busy
            try:
                res = post(OLLAMA + "/v1/chat/completions", body)
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(10)
        dax = extract(res["choices"][0]["message"]["content"])
        ran, detail = run_check(ws, sm, dax) if dax else (False, "no dax block")
        p, usage = judge(r["request"], dax, judge_schema(sch)) if ran else (None, {})
        tin += usage.get("cost", 0)
        ok = ran and (p or 0) >= args.min_judge
        rows.append({**r, "dax": dax, "ran": ran, "detail": str(detail)[:300], "judge": p, "ok": ok,
                     "judge_reason": usage.get("reason", "")})
        print(f"{'ok ' if ok else 'BAD'} run={ran!s:5} judge={p if p is None else round(p, 2)}  {r['request'][:70]}")
    out.write_text("".join(json.dumps(x) + "\n" for x in rows))
    n = len(rows)
    print(f"{args.model}: n={n} runs={sum(x['ran'] for x in rows)}/{n} correct={sum(x['ok'] for x in rows)}/{n}"
          f"  judge ${tin:.3f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["requests", "answers", "rejudge", "build", "eval"])
    ap.add_argument("--model", default="fabric-local:4b-v4-gpu", help="eval: Ollama model")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-judge", type=float, default=0.6)
    args = ap.parse_args()
    {"requests": make_requests, "answers": answers, "rejudge": rejudge, "build": build, "eval": evaluate}[args.cmd](args)


if __name__ == "__main__":
    assert check_query("Total Sales = SUM(Sales[Line Total])").startswith("DEFINE MEASURE 'Sales'[__check] = SUM(")
    assert check_query("EVALUATE ROW(\"x\", 1)") == "EVALUATE ROW(\"x\", 1)"
    assert extract("x\n```dax\nA = 1\n```") == "A = 1"
    assert extract("```dax\n[My M] = SUM(T[c])\n```") == "My M = SUM(T[c])"
    main()
