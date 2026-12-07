"""The report plan: the JSON contract between the model (which writes it), check.py (which runs it) and pbir.py
(which turns it into a Power BI page).

    {"page": "Sales overview", "visuals": [
      {"type": "bar", "title": "Top categories", "fields": ["Product[Category]"], "top_n": 5,
       "measures": [{"name": "Sales", "existing": "Total Sales"}]}]}

A measure is one of: {"name", "existing": "<model measure>"} | {"name", "agg", "column", "filter"?} (neutral: any
tool, any source) | {"name", "dax"} (only where the source can run DAX).
"""
import json
import re

TYPES = ("card", "bar", "column", "line", "table", "pie")
AGGS = {"sum": "SUM", "count": "COUNT", "distinctcount": "DISTINCTCOUNT", "average": "AVERAGE", "min": "MIN", "max": "MAX"}

SYSTEM = """You design one Power BI report page from the model below. Reply with JSON only, in this shape:
{{"page": "<page title>", "visuals": [
  {{"type": "card|bar|column|line|table|pie", "title": "<title>", "fields": ["Table[Column]"], "top_n": <number or null>,
   "measures": [{{"name": "<label>", "existing": "<measure name>"}}]}}]}}
A measure is {{"name", "existing": "<measure>"}} (prefer this: reuse the model's measures), or
{{"name", "agg": "sum|count|distinctcount|average|min|max", "column": "Table[Column]", "filter": null}}.{native}
A card has no fields. Every other visual has at least one field. Use only the tables, columns and measures listed.
Fields from different tables must be joined by a relationship. Do not repeat a page the report already has.

TABLES
{tables}
MEASURES
{measures}
RELATIONSHIPS
{rels}
EXISTING PAGES
{pages}"""
NATIVE = '\nOr {"name", "dax": "<DAX expression>"} when nothing else fits.'


def q(table):
    return "'" + table.replace("'", "''") + "'"


def ref(s):
    """'Sales[Amount]' -> ('Sales', 'Amount'); the table may contain spaces."""
    m = re.fullmatch(r"\s*(.+?)\[(.+)\]\s*", s or "")
    if not m:
        raise ValueError(f"not Table[Column]: {s!r}")
    return m[1], m[2]


def measure_dax(m):
    if "existing" in m:
        return f"[{m['existing']}]"
    if "dax" in m:
        return m["dax"]
    t, c = ref(m["column"])
    expr = f"{AGGS[m['agg']]}({q(t)}[{c}])"
    f = m.get("filter")
    if f:
        ft, fc = ref(f["column"])
        expr = f'CALCULATE({expr}, {q(ft)}[{fc}] = "{str(f["value"]).replace(chr(34), chr(34) * 2)}")'
    return expr


def system_prompt(sch, rels, pages, native_ok=True):
    return SYSTEM.format(
        native=NATIVE if native_ok else "",
        tables="\n".join(f"{t['table']}[{c['name']}]: {c['type']}" for t in sch["tables"] for c in t["columns"]),
        measures="\n".join(f"[{m['name']}]" for m in sch["measures"]) or "(none)",
        rels="\n".join(f"{r['from_table']}[{r['from_column']}] -> {r['to_table']}[{r['to_column']}]"
                       + ("" if r.get("active", True) else " (inactive)") for r in rels) or "(none)",
        pages="\n".join(f"{p['title']}: " + ", ".join(v["type"] for v in p["visuals"]) for p in pages) or "(none)")


def parse(answer):
    """The first JSON object in the model's reply, or None."""
    dec = json.JSONDecoder()
    for i, ch in enumerate(answer):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(answer, i)
            except ValueError:
                continue
            if isinstance(obj, dict):
                for v in obj.get("visuals") or []:  # small models copy the [Name] style from the prompt
                    for m in (v.get("measures") or []) if isinstance(v, dict) else []:
                        if isinstance(m, dict) and isinstance(m.get("existing"), str):
                            m["existing"] = re.sub(r"^\[(.*)\]$", r"\1", m["existing"].strip())
                return obj
    return None


def validate(p, sch, native_ok):
    """Problems with a plan, as text; empty means it can be checked and written."""
    cols = {f"{t['table']}[{c['name']}]" for t in sch["tables"] for c in t["columns"]}
    measures = {m["name"] for m in sch["measures"]}
    visuals = p.get("visuals") if isinstance(p, dict) else None
    if not isinstance(visuals, list) or not visuals:
        return ["the plan has no visuals"]
    errs = []
    for i, v in enumerate(visuals, 1):
        if not isinstance(v, dict):
            errs.append(f"visual {i}: must be an object, got {v!r}")
            continue
        at = f"visual {i} ({v.get('title', '')})"
        if v.get("type") not in TYPES:
            errs.append(f"{at}: unknown type {v.get('type')!r}, use one of {', '.join(TYPES)}")
        fields = v.get("fields") or []
        if not isinstance(fields, list):
            errs.append(f"{at}: fields must be a list")
            fields = []
        if v.get("type") == "card" and fields:
            errs.append(f"{at}: a card has no fields")
        if v.get("type") not in ("card", None) and not fields:
            errs.append(f"{at}: needs at least one field")
        errs += [f"{at}: no column {f}" for f in fields if f not in cols]
        ms = v.get("measures") or []
        if not ms:
            errs.append(f"{at}: needs at least one measure")
        for m in ms:
            if not isinstance(m, dict):
                errs.append(f"{at}: a measure must be an object, got {m!r}")
            elif "existing" in m:
                if m["existing"] not in measures:
                    errs.append(f"{at}: no measure [{m['existing']}]")
            elif "dax" in m:
                if not native_ok:
                    errs.append(f"{at}: a dax measure can't be checked on this source; use agg")
            elif m.get("agg") not in AGGS:
                errs.append(f"{at}: unknown agg {m.get('agg')!r}, use one of {', '.join(AGGS)}")
            else:
                errs += [f"{at}: no column {c}" for c in (m.get("column"), (m.get("filter") or {}).get("column"))
                         if c is not None and c not in cols]
    return errs
