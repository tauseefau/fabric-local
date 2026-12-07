#!/usr/bin/env python3
"""Plan, check and write a report page from a request: the engine behind `fl page` and `fl preview`.

    python3 scripts/page.py [--preview] [--show-sent] [--share-names] SOURCE "sales overview: top categories, trend"

SOURCE is a local Power BI project (.pbip, .Report or .SemanticModel path), a published model `workspace/model`,
or an Excel/CSV file. The local model plans the page; every visual's query runs on the source; if the plan is
invalid or a visual fails and FL_ESCALATE is set, the request goes once to that model, names masked and data
values removed unless it is a local Ollama model or --share-names is given. Pages are written only into a copy
of a local project.
"""
import argparse
import copy
import json
import os
import re
import subprocess
from pathlib import Path

import ask
import check
import escalate
import mask
import pbi
import pbir
import plan
import sheets

DEFAULT_MODEL = os.environ.get("FABRIC_LOCAL_MODEL", "hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M")


def local(path):
    """A Windows path (C:\\...) as a WSL path; other paths unchanged."""
    if re.match(r"^[A-Za-z]:\\", path):
        return subprocess.run(["wslpath", "-u", path], capture_output=True, text=True).stdout.strip()
    return path


def load(source):
    """Schema, relationships, existing pages and how to check, for any kind of source."""
    path = local(source)
    if Path(path).suffix.lower() in (".csv", ".xlsx"):
        return {"kind": "sheets", "path": path, "sch": sheets.schema(path), "rels": [], "pages": [], "native_ok": False}
    if Path(path.rstrip("/\\")).exists():
        parts = pbi.pbip_parts(path)
        sch = pbi.schema(parts)
        return {"kind": "pbip", "path": path, "sch": sch, "rels": pbi.relationships(parts),
                "pages": pbir.read_pages(pbir.report_dir(path)), "native_ok": True,
                "src": {"kind": "pbip", "path": path, "tables": [t["table"] for t in sch["tables"]]}}
    ws, sm = pbi.ids(*source.split("/", 1))
    parts = pbi.definition(ws, sm)
    return {"kind": "fabric", "path": source, "sch": pbi.schema(parts), "rels": pbi.relationships(parts), "pages": [],
            "native_ok": True, "src": {"kind": "fabric", "ws": ws, "sm": sm}}


def check_all(ctx, p):
    """[(title, status, detail)] and the rows behind each OK visual."""
    results, rows = [], []
    for v in p["visuals"]:
        status, out = sheets.run(v, ctx["path"]) if ctx["kind"] == "sheets" else check.rows(v, ctx["src"])
        ok = status == "OK"
        results.append((v.get("title", ""), status, f"{len(out)} rows" if ok else out))
        rows.append(out if ok else [])
    return results, rows


def hide_values(p):
    """The plan with filter values replaced by V1, V2, ... (data values never leave), and the values."""
    p, values = copy.deepcopy(p), {}
    for v in p.get("visuals") or []:
        for m in (v.get("measures") or []) if isinstance(v, dict) else []:
            if isinstance(m, dict) and isinstance(m.get("filter"), dict) and "value" in m["filter"]:
                tok = f"V{len(values) + 1}"
                values[tok] = m["filter"]["value"]
                m["filter"]["value"] = tok
    return p, values


def show_values(p, values):
    for v in p.get("visuals") or []:
        for m in (v.get("measures") or []) if isinstance(v, dict) else []:
            if isinstance(m, dict) and isinstance(m.get("filter"), dict) and m["filter"].get("value") in values:
                m["filter"]["value"] = values[m["filter"]["value"]]
    return p


def build(source, request, model, share_names=False, write=False):
    ctx = load(source)
    sch = ctx["sch"]
    system = plan.system_prompt(sch, ctx["rels"], ctx["pages"], ctx["native_ok"])
    p = plan.parse(ask.chat(model, system, request))
    errors = plan.validate(p, sch, ctx["native_ok"]) if p else ["the reply has no JSON plan"]
    results, rows = check_all(ctx, p) if not errors else ([], [])
    out = {"plan": p, "errors": errors, "results": results, "rows": rows, "page": None, "copy": None,
           "escalated": False, "sent": None, "mapping": None, "target": None}

    failed = errors or [f"visual {t}: {d}" for t, s, d in results if s == "ERROR"]
    target = escalate.target()
    if failed and target:
        masked = not (share_names or escalate.is_local(target))
        m = mask.Masker(sch)
        first, values = hide_values(p) if p else (None, {})
        prompt = (system + "\n\nREQUEST\n" + request + "\n\nA first plan failed these checks:\n" + "\n".join(failed)
                  + (("\n\nFIRST PLAN\n" + json.dumps(first, ensure_ascii=False)) if first else "")
                  + "\n\nReply with the corrected JSON plan only.")
        sent = m.text(prompt) if masked else prompt
        reply = escalate.ask(sent)
        p2 = plan.parse(m.unmask(reply) if masked else reply) if reply else None
        if p2:
            show_values(p2, values)
        errors2 = plan.validate(p2, sch, ctx["native_ok"]) if p2 else ["the bigger model gave no JSON plan"]
        escalate.log({"target": target, "masked": masked, "sent": sent, "mapping": m.mapping() if masked else None,
                      "reply_ok": not errors2})
        out.update(escalated=True, sent=sent, target=target, mapping=m.mapping() if masked else None)
        if not errors2:
            results, rows = check_all(ctx, p2)
            out.update(plan=p2, errors=[], results=results, rows=rows)
        else:
            out["errors"] = errors + [f"after escalation: {e}" for e in errors2]

    if write and ctx["kind"] == "pbip" and not out["errors"]:
        keep = [v for v, (_, s, _) in zip(out["plan"]["visuals"], out["results"]) if s != "ERROR"]
        if keep:
            rdir = pbir.copy_project(ctx["path"])
            out["page"] = pbir.write_page(rdir, {**out["plan"], "visuals": keep})
            out["copy"] = str(rdir.parent / (rdir.name[:-len(".Report")] + ".pbip"))
    return out


def report(r, show_sent=False, preview=False):
    p = r["plan"] or {}
    via = f"escalated to: {r['target']}" if r["escalated"] else "local model"
    print(f"page: {p.get('page', '(none)')}   ({via})")
    for e in r["errors"]:
        print(f"  problem: {e}")
    for (title, status, detail), rows in zip(r["results"], r["rows"] or [[]] * len(r["results"])):
        print(f"  {status:<12} {title}" + ("" if status == "OK" else f": {detail}"))
        if preview and rows:
            for row in rows[:5]:
                print("      " + " | ".join(f"{k.strip('[]')}={v}" for k, v in row.items()))
    if r["copy"]:
        print(f"\nwritten to a copy: {r['copy']}  (open it in Power BI Desktop; the original is unchanged)")
    elif not preview and not r["errors"]:
        print("\nnothing written: pages are written into a copy of a local Power BI project (.pbip)")
    if show_sent:
        if not r["sent"]:
            print("\nWhat left your PC: nothing left this PC.")
        else:
            print(f"\nWhat left your PC (sent to {r['target']}), exactly:\n{r['sent']}")
            if r["mapping"]:
                print("\nYour name -> sent as (role)")
                for real, tok, role in r["mapping"]:
                    print(f"  {real} -> {tok} ({role})")
            print("No data values were sent." if r["mapping"] else "Names were sent as they are (local model or --share-names); no data values.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source")
    ap.add_argument("request")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--preview", action="store_true", help="check and show the numbers; write nothing")
    ap.add_argument("--show-sent", action="store_true", help="print exactly what was sent to FL_ESCALATE")
    ap.add_argument("--share-names", action="store_true", help="send real names (never data values) when escalating")
    a = ap.parse_args()
    if not a.preview and "/" in a.source and not Path(local(a.source).rstrip("/\\")).exists() \
            and Path(a.source).suffix.lower() not in (".csv", ".xlsx"):
        print("writing pages for a published model comes next; use: fl preview workspace/model \"request\"")
        raise SystemExit(1)
    r = build(a.source, a.request, a.model, a.share_names, write=not a.preview)
    report(r, a.show_sent, a.preview)
    raise SystemExit(0 if not r["errors"] else 1)


if __name__ == "__main__":
    main()
