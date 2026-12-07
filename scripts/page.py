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


def is_windows_path(path):
    return bool(re.match(r"^[A-Za-z]:[\\/]", path)) or path.startswith("\\\\")


def local(path):
    """A Windows path (C:\\..., C:/..., \\\\wsl$\\...) as a WSL path; other paths unchanged."""
    if not is_windows_path(path):
        return path
    r = subprocess.run(["wslpath", "-u", path], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise SystemExit(f"could not convert the Windows path {path} (run this in WSL, or give a Linux path)")
    return r.stdout.strip()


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


def sanitize(p, sch, native_ok):
    """The first plan as it may leave this PC: only its structure and schema names. Titles and measure names become
    "visual 1" / "m1", names not in the schema become <unknown ...>, DAX is hidden, filter values become V1, V2, ...
    Returns (clean plan, {token: value})."""
    cols = {f"{t['table']}[{c['name']}]" for t in sch["tables"] for c in t["columns"]}
    measures = {m["name"] for m in sch["measures"]}
    known = lambda x, ok, what: x if isinstance(x, str) and x in ok else f"<unknown {what}>"
    values, visuals = {}, []
    for i, v in enumerate((p or {}).get("visuals") or [] if isinstance((p or {}).get("visuals"), list) else [], 1):
        if not isinstance(v, dict):
            visuals.append({"title": f"visual {i}", "type": "<not an object>", "fields": [], "measures": []})
            continue
        ms = []
        for j, m in enumerate(v.get("measures") if isinstance(v.get("measures"), list) else [], 1):
            if not isinstance(m, dict):
                ms.append("<not an object>")
            elif "existing" in m:
                ms.append({"name": f"m{j}", "existing": known(m["existing"], measures, "measure")})
            elif "dax" in m:
                ms.append({"name": f"m{j}", "dax": "<dax measure>"})
            else:
                c = {"name": f"m{j}", "agg": known(m.get("agg"), plan.AGGS, "agg"), "column": known(m.get("column"), cols, "column")}
                f = m.get("filter")
                if isinstance(f, dict):
                    tok = f"V{len(values) + 1}"
                    values[tok] = f.get("value")
                    c["filter"] = {"column": known(f.get("column"), cols, "column"), "value": tok}
                elif f is not None:
                    c["filter"] = "<bad filter>"
                ms.append(c)
        top = v.get("top_n")
        grain = v.get("grain") if v.get("grain") in plan.GRAINS else None
        visuals.append({"type": known(v.get("type"), plan.TYPES, "type"), "title": f"visual {i}", "grain": grain,
                        "fields": [known(f, cols, "column") for f in v["fields"]] if isinstance(v.get("fields"), list) else [],
                        "measures": ms, "top_n": top if isinstance(top, int) else None})
    return {"page": "page", "visuals": visuals}, values


def show_values(p, values):
    for v in p.get("visuals") or []:
        for m in (v.get("measures") or []) if isinstance(v, dict) else []:
            f = m.get("filter") if isinstance(m, dict) else None
            if isinstance(f, dict) and isinstance(f.get("value"), str) and f["value"] in values:
                f["value"] = values[f["value"]]
    return p


def unmask_obj(x, m):
    """Unmask every string in a parsed reply (after parsing, so names with quotes can't break the JSON)."""
    if isinstance(x, dict):
        return {k: unmask_obj(v, m) for k, v in x.items()}
    if isinstance(x, list):
        return [unmask_obj(v, m) for v in x]
    return m.unmask(x) if isinstance(x, str) else x


def mask_obj(x, m):
    if isinstance(x, dict):
        return {k: mask_obj(v, m) for k, v in x.items()}
    if isinstance(x, list):
        return [mask_obj(v, m) for v in x]
    return m.text(x) if isinstance(x, str) else x


def escalation_prompt(ctx, request, p, results, masked, m):
    """What goes to FL_ESCALATE: instructions as they are; schema, request, problems and first plan masked."""
    pages = [{"title": f"page {i}", "visuals": pg["visuals"]} for i, pg in enumerate(ctx["pages"], 1)]
    head, data = plan.system_prompt(ctx["sch"], ctx["rels"], pages, ctx["native_ok"]).split("\nTABLES\n", 1)
    clean, values = sanitize(p, ctx["sch"], ctx["native_ok"])
    problems = (plan.validate(clean, ctx["sch"], ctx["native_ok"]) if p else ["the reply had no JSON plan"]) + \
        [f"visual {i}: its query failed on the data" for i, (_, s, _) in enumerate(results, 1) if s == "ERROR"]
    data, body = "TABLES\n" + data, "\n".join(problems)
    if masked:
        data, request, body, clean = m.text(data), m.text(request), m.text(body), mask_obj(clean, m)
    prompt = (head + "\n" + data + "\n\nREQUEST\n" + request + "\n\nA first plan failed these checks:\n" + body
              + "\n\nFIRST PLAN\n" + json.dumps(clean, ensure_ascii=False) + "\n\nReply with the corrected JSON plan only.")
    return prompt, values


def build(source, request, model, share_names=False, write=False):
    ctx = load(source)
    sch = ctx["sch"]
    system = plan.system_prompt(sch, ctx["rels"], ctx["pages"], ctx["native_ok"])
    p = plan.repair(plan.parse(ask.chat(model, system, request)), sch)
    errors = plan.validate(p, sch, ctx["native_ok"]) if p else ["the reply has no JSON plan"]
    results, rows = check_all(ctx, p) if not errors else ([], [])
    out = {"plan": p, "errors": errors, "results": results, "rows": rows, "page": None, "copy": None,
           "escalated": False, "sent": None, "mapping": None, "target": None, "escalation_failed": None,
           "notes": []}

    target = escalate.target()
    if (errors or any(st == "ERROR" for _, st, _ in results)) and target:
        masked = not (share_names or escalate.is_local(target))
        m = mask.Masker(sch)
        sent, values = escalation_prompt(ctx, request, p, results, masked, m)
        reply = escalate.ask(sent)
        p2 = plan.parse(reply) if reply else None
        if p2:
            p2 = plan.repair(show_values(unmask_obj(p2, m) if masked else p2, values), sch)
        errors2 = plan.validate(p2, sch, ctx["native_ok"]) if p2 else ["the bigger model gave no JSON plan"]
        escalate.log({"target": target, "masked": masked, "sent": sent, "mapping": m.mapping() if masked else None,
                      "reply_ok": not errors2})
        out.update(escalated=True, sent=sent, target=target, mapping=m.mapping() if masked else None)
        if not errors2:
            results, rows = check_all(ctx, p2)
            out.update(plan=p2, errors=[], results=results, rows=rows)
        elif errors:
            out["errors"] = errors + [f"after escalation: {e}" for e in errors2]
        else:  # the local plan was valid: keep its OK visuals
            out["escalation_failed"] = errors2

    if write and ctx["kind"] == "pbip" and not out["errors"]:
        keep = [v for v, (_, s, _) in zip(out["plan"]["visuals"], out["results"]) if s != "ERROR"]
        if keep:
            rdir = pbir.copy_project(ctx["path"])
            out["page"] = pbir.write_page(rdir, {**out["plan"], "visuals": keep})
            out["copy"] = str(rdir.parent / (rdir.name[:-len(".Report")] + ".pbip"))
            if any(v.get("grain") for v in keep):
                out["notes"].append("the page shows dates by day: Power BI groups by month only with a month column or "
                                    "a date hierarchy in the model (fl never edits your model); the preview shows months")
    return out


def report(r, show_sent=False, preview=False):
    p = r["plan"] or {}
    via = f"escalated to: {r['target']}" if r["escalated"] else "local model"
    print(f"page: {p.get('page', '(none)')}   ({via})")
    for e in r["errors"]:
        print(f"  problem: {e}")
    if r.get("escalation_failed"):
        print(f"  escalation did not help ({'; '.join(r['escalation_failed'])}); keeping the local plan")
    for (title, status, detail), rows in zip(r["results"], r["rows"] or [[]] * len(r["results"])):
        print(f"  {status:<12} {title}" + ("" if status == "OK" else f": {detail}"))
        if preview and rows:
            for row in rows[:5]:
                print("      " + " | ".join(f"{k.strip('[]')}={v}" for k, v in row.items()))
    for n in r.get("notes") or []:
        print(f"  note: {n}")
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
            print(("Names were masked. " if r["mapping"] else "Names were sent as they are (local model or --share-names). ")
                  + "No query results, filter values, titles or error details were sent. "
                  "Your request was sent as you typed it (names masked): check it above.")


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
