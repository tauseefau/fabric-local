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
GRAINS = ("month", "quarter", "year")
AGGS = {"sum": "SUM", "count": "COUNT", "distinctcount": "DISTINCTCOUNT", "average": "AVERAGE", "min": "MIN", "max": "MAX"}

SYSTEM = """You design one Power BI report page from the model below. Reply with JSON only, in this shape:
{{"page": "<page title>", "visuals": [
  {{"type": "card|bar|column|line|table|pie", "title": "<title>", "fields": ["Table[Column]"], "top_n": <number or null>,
   "measures": [{example}]}}]}}
{measure_kinds}{native}
For a trend over time use one date field and add "grain": "month" (or "quarter", "year"); prefer a month column
if the model has one. A card has no fields. Every other visual has at least one field. Use only the tables, columns and measures listed.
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
    """'Sales[Amount]' -> ('Sales', 'Amount'). Splits at the last '[' not inside the column, so 'T[1][x]' -> ('T[1]', 'x')."""
    m = re.fullmatch(r"\s*(.+)\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\s*", s) if isinstance(s, str) else None
    if not m:
        raise ValueError(f"not Table[Column]: {s!r}")
    return m[1], m[2]


def b(name):
    """A column or measure name inside DAX brackets: ] is written ]]."""
    return "[" + name.replace("]", "]]") + "]"


def measure_dax(m):
    if "existing" in m:
        return b(m["existing"])
    if "dax" in m:
        return m["dax"]
    t, c = ref(m["column"])
    expr = f"{AGGS[m['agg']]}({q(t)}{b(c)})"
    f = m.get("filter")
    if f:
        ft, fc = ref(f["column"])
        expr = f'CALCULATE({expr}, {q(ft)}{b(fc)} = "{str(f["value"]).replace(chr(34), chr(34) * 2)}")'
    return expr


def system_prompt(sch, rels, pages, native_ok=True):
    agg = '{"name", "agg": "sum|count|distinctcount|average|min|max", "column": "Table[Column]", "filter": null}'
    if sch["measures"]:
        example = '{{"name": "<label>", "existing": "<measure name>"}}'
        kinds = 'A measure is {"name", "existing": "<measure>"} (prefer this: reuse the model\'s measures), or\n' + agg + "."
    else:  # spreadsheets: a column is not a measure
        example = '{{"name": "<label>", "agg": "sum", "column": "Table[Column]", "filter": null}}'
        kinds = "This source has no measures. Every measure is " + agg + "."
    return SYSTEM.format(
        example=example.replace("{{", "{").replace("}}", "}"), measure_kinds=kinds,
        native=NATIVE if native_ok else "",
        tables="\n".join(f"{t['table']}[{c['name']}]: {c['type']}" for t in sch["tables"] for c in t["columns"]),
        measures="\n".join(f"[{m['name']}]" for m in sch["measures"]) or "(none)",
        rels="\n".join(f"{r['from_table']}[{r['from_column']}] -> {r['to_table']}[{r['to_column']}]"
                       + ("" if r.get("active", True) else " (inactive)") for r in rels) or "(none)",
        pages="\n".join(f"{p['title']}: " + ", ".join(v["type"] for v in p["visuals"]) for p in pages) or "(none)")


def parse(answer):
    """The plan in the model's reply: the first JSON object with "visuals", else the first object, else None."""
    dec, found = json.JSONDecoder(), []
    for i, ch in enumerate(answer):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(answer, i)
            except ValueError:
                continue
            if isinstance(obj, dict):
                found.append(obj)
                if "visuals" in obj:
                    break
    if not found:
        return None
    obj = next((o for o in found if "visuals" in o), found[0])
    for v in _list(obj.get("visuals")):  # small models copy the [Name] style from the prompt
        for m in _list(v.get("measures")) if isinstance(v, dict) else []:
            if isinstance(m, dict) and isinstance(m.get("existing"), str):
                m["existing"] = re.sub(r"^\[(.*)\]$", r"\1", m["existing"].strip())
    return obj


def _list(x):
    return x if isinstance(x, list) else []


def _str(x):
    return x if isinstance(x, str) else None


def validate(p, sch, native_ok):
    """Problems with a plan, as text; empty means check.py and pbir.py can use it. Never raises on model output."""
    cols = {f"{t['table']}[{c['name']}]" for t in sch["tables"] for c in t["columns"]}
    measures = {m["name"] for m in sch["measures"]}
    types = {f"{t['table']}[{c['name']}]": c["type"] for t in sch["tables"] for c in t["columns"]}
    visuals = p.get("visuals") if isinstance(p, dict) else None
    if not isinstance(visuals, list) or not visuals:
        return ["the plan has no visuals"]
    errs = []
    for i, v in enumerate(visuals, 1):
        if not isinstance(v, dict):
            errs.append(f"visual {i}: must be an object, got {v!r}")
            continue
        at = f"visual {i} ({v.get('title', '')})"
        typ = _str(v.get("type"))
        if typ not in TYPES:
            errs.append(f"{at}: unknown type {v.get('type')!r}, use one of {', '.join(TYPES)}")
        fields = v.get("fields") or []
        if not isinstance(fields, list):
            errs.append(f"{at}: fields must be a list")
            fields = []
        if typ == "card" and fields:
            errs.append(f"{at}: a card has no fields")
        if typ in TYPES and typ != "card" and not fields:
            errs.append(f"{at}: needs at least one field")
        errs += [f"{at}: no column {f!r}" for f in fields if _str(f) not in cols]
        grain = v.get("grain")
        if grain is not None:
            if grain not in GRAINS:
                errs.append(f"{at}: grain must be one of {', '.join(GRAINS)} or null")
            elif len(fields) != 1 or types.get(_str(fields[0])) not in ("dateTime", "date"):
                errs.append(f"{at}: grain needs exactly one date field")
        if v.get("top_n") is not None and not (isinstance(v["top_n"], int) and v["top_n"] > 0):
            errs.append(f"{at}: top_n must be a positive whole number or null")
        ms = v.get("measures")
        if not isinstance(ms, list) or not ms:
            errs.append(f"{at}: needs a list of at least one measure")
            ms = []
        for m in ms:
            if not isinstance(m, dict):
                errs.append(f"{at}: a measure must be an object, got {m!r}")
            elif "existing" in m:
                if _str(m["existing"]) not in measures:
                    errs.append(f"{at}: no measure {m['existing']!r}")
            elif "dax" in m:
                if not native_ok:
                    errs.append(f"{at}: a dax measure can't be checked on this source; use agg")
                elif not _str(m["dax"]):
                    errs.append(f"{at}: dax must be text")
            elif _str(m.get("agg")) not in AGGS:
                errs.append(f"{at}: unknown agg {m.get('agg')!r}, use one of {', '.join(AGGS)}")
            else:
                f = m.get("filter")
                if f is not None and not (isinstance(f, dict) and "value" in f and _str(f.get("column")) in cols):
                    errs.append(f"{at}: filter must be {{\"column\": \"Table[Column]\", \"value\": ...}} with a listed column")
                if _str(m.get("column")) not in cols:
                    errs.append(f"{at}: no column {m.get('column')!r}")
    return errs


def repair(p, sch):
    """Fix one mistake small models make, when the fix is certain: a visual with a grain but no date field gets
    the date column of its table, if that table has exactly one. Anything less certain is left to validate()."""
    dates = {}
    for t in sch["tables"]:
        ds = [c["name"] for c in t["columns"] if c["type"] in ("dateTime", "date")]
        dates[t["table"]] = ds
    for v in (p or {}).get("visuals") or [] if isinstance(p, dict) else []:
        if not isinstance(v, dict) or v.get("grain") not in GRAINS or not isinstance(v.get("fields"), list):
            continue
        refs = [x for x in v["fields"] + [m.get("column") for m in v.get("measures") or [] if isinstance(m, dict)]
                if isinstance(x, str)]
        try:
            tables = {ref(x)[0] for x in refs}
        except ValueError:
            continue
        if any(dates.get(ref(f)[0]) and ref(f)[1] in dates[ref(f)[0]] for f in v["fields"] if isinstance(f, str)):
            continue
        if len(tables) == 1 and len(dates.get(next(iter(tables)), [])) == 1:
            t = next(iter(tables))
            v["fields"] = [f"{t}[{dates[t][0]}]"]
    return p
