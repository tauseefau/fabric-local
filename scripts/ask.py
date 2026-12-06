#!/usr/bin/env python3
"""Ask the local fine-tuned model, using the skills installed right now.

    python3 scripts/ask.py "Create a deployment pipeline with dev, test and prod"
    python3 scripts/ask.py --dax "Create a YoY % measure for Total Sales"
    python3 scripts/ask.py --sql "Total sales by territory name"

Skill mode reads the installed SKILL.md files on every call, so updated or new
skills are used without retraining: embeddings narrow all skills to 5
candidates, the model picks one, then answers from that skill's closest section.
"""
import argparse
import json
import math
import os
import urllib.request
from pathlib import Path

from build_dataset import SQL_SYSTEM, bad_identifiers, schema_block
from build_extra import ALL_MEASURES, DAX_SYSTEM, bad_dax
from skills import code_blocks, doc_prompt, load_skills, router_prompt, sections

ROOT = Path(__file__).resolve().parent.parent
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")


def post(path, body):
    req = urllib.request.Request(OLLAMA + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


def embed(texts, model):
    return post("/api/embed", {"model": model, "input": texts})["embeddings"]


def top(query, texts, k, model):
    # shortcut: re-embeds every call (seconds for one skill); cache by file mtime if it gets slow.
    q, *vs = embed([query] + texts, model)
    cos = [sum(a * b for a, b in zip(q, v)) / (math.hypot(*q) * math.hypot(*v)) for v in vs]
    return sorted(range(len(texts)), key=lambda i: -cos[i])[:k]


def chat(model, system, user):
    r = post("/api/chat", {"model": model, "stream": False, "options": {"temperature": 0},
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": user}]})
    return r["message"]["content"].strip()


def gold_tables(contract):
    return [{"table": t["table"].split(".", 1)[1], "columns": t["columns"]}
            for t in contract["tables"] if t["table"].startswith("gold.")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("request")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dax", action="store_true")
    mode.add_argument("--sql", action="store_true")
    ap.add_argument("--model", default="fabric-local:3b")
    ap.add_argument("--embed-model", default="nomic-embed-text")
    ap.add_argument("--contract", default=str(ROOT.parent / "fabric-airgap" / "contract.json"))
    ap.add_argument("--all-layers", action="store_true", help="--sql: search bronze/silver too, not just gold")
    ap.add_argument("--measures", default=",".join(ALL_MEASURES), help="existing measures, comma-separated")
    ap.add_argument("--semantic-model", metavar="WORKSPACE/MODEL",
                    help="--dax: read tables and measures from this live model and run the answer on it")
    ap.add_argument("--pbip", metavar="PATH", help="--dax: read tables and measures from a local Power BI project")
    args = ap.parse_args()

    if args.dax and args.pbip:
        import pbi
        from dax_teach import dax_system
        sch = pbi.schema(pbi.pbip_parts(args.pbip))
        print(chat(args.model, dax_system(sch, [m["name"] for m in sch["measures"]]), args.request))
        print("\nNOT CHECKED: written from the local project's schema; run it in Power BI Desktop (DAX query view)")
        return

    if args.dax and args.semantic_model:
        import pbi
        from dax_teach import dax_system, extract, run_check
        ws, sm = pbi.ids(*args.semantic_model.split("/", 1))
        sch = pbi.schema(pbi.definition(ws, sm))
        answer = chat(args.model, dax_system(sch, [m["name"] for m in sch["measures"]]), args.request)
        print(answer)
        ran, detail = run_check(ws, sm, extract(answer))
        print(f"\n{'OK: runs on' if ran else 'ERROR on'} {args.semantic_model}: {detail}")
        return

    if args.dax or args.sql:
        contract = json.loads(Path(args.contract).read_text())
        if args.dax:
            tables = gold_tables(contract)
            system = DAX_SYSTEM.format(
                tables="\n".join(f"- {t['table']}(" + ", ".join(f"{c['name']}: {c['type']}" for c in t["columns"]) + ")"
                                 for t in tables),
                measures="\n".join(f"- [{m.strip()}]" for m in args.measures.split(",") if m.strip()) or "(none)")
        else:
            tables = [t for t in contract["tables"] if args.all_layers or t["table"].startswith("gold.")]
            lines = schema_block(tables).splitlines()
            picked = [tables[i] for i in top(args.request, lines, 3, args.embed_model)]
            system = SQL_SYSTEM.format(schema=schema_block(picked))
        answer = chat(args.model, system, args.request)
        print(answer)
        bad = bad_dax({"system": system, "assistant": answer}) + bad_identifiers({"system": system, "assistant": answer})
        if bad:
            print(f"\nWARNING: not in the schema, likely invented: {bad}")
        return

    skills = load_skills()
    idx = top(args.request, [f"{s['name']}: {s['description']}" for s in skills], 5, args.embed_model)
    cands = [skills[i] for i in idx]
    choice = chat(args.model, router_prompt(cands), args.request).strip("` \n")
    print(f"skill: {choice}   (candidates: {', '.join(c['name'] for c in cands)})")
    skill = next((c for c in cands if c["name"] == choice), None)
    if skill is None:
        return
    secs = sections(skill, max_words=120)  # same excerpt size the model was trained on
    if not secs:
        print(f"read {skill['path']}")
        return
    heading, excerpt = secs[top(args.request, [f"{h}\n{t}" for h, t in secs], 1, args.embed_model)[0]]
    print(f"section: {heading}   ({skill['path']})\n")
    answer = chat(args.model, doc_prompt(skill["name"], excerpt), args.request)
    print(answer)
    norm = lambda t: " ".join(t.split())
    if any(norm(code) not in norm(excerpt) for _, code in code_blocks(answer)):
        print(f"\nWARNING: this code is not in the excerpt, so it is probably invented. Read {skill['path']}")
        for lang, code in code_blocks(excerpt):
            print(f"\nCode in the excerpt, copied exactly:\n```{lang}\n{code}\n```")


if __name__ == "__main__":
    main()
