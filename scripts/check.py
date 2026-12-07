"""Run each planned visual's query on its source before it goes into a report: OK, ERROR or NOT CHECKED."""
import desktop
import pbi
from plan import b, measure_dax, q, ref


def visual_query(v):
    """The DAX query a visual would run: a ROW for a card, else its fields and measures, biggest first."""
    ms = ", ".join(f'"m{i}", {measure_dax(m)}' for i, m in enumerate(v["measures"], 1))
    if v["type"] == "card":
        return f"EVALUATE ROW({ms})"
    if v.get("grain"):  # one date field, grouped by period: each period's measure computed over its dates
        t, c = ref(v["fields"][0])
        d = q(t) + b(c)
        key = {"month": "DATE(YEAR({d}), MONTH({d}), 1)", "quarter": "DATE(YEAR({d}), (QUARTER({d}) - 1) * 3 + 1, 1)",
               "year": "DATE(YEAR({d}), 1, 1)"}[v["grain"]].format(d=d)
        ms = ", ".join(f'"m{i}", CALCULATE({measure_dax(m)}, FILTER(ALL({d}), {key} = [@p]))'
                       for i, m in enumerate(v["measures"], 1))
        return (f'EVALUATE TOPN({v.get("top_n") or 1000}, ADDCOLUMNS(DISTINCT(SELECTCOLUMNS(VALUES({d}), "@p", {key})), '
                f"{ms}), [@p], ASC) ORDER BY [@p]")
    cols = ", ".join(q(t) + b(c) for t, c in map(ref, v["fields"]))
    order = cols.split(", ")[0] if v["type"] == "line" else "[m1] DESC"  # a trend reads left to right
    return f"EVALUATE TOPN({v.get('top_n') or 1000}, SUMMARIZECOLUMNS({cols}, {ms}), [m1], DESC) ORDER BY {order}"


def rows(v, source):
    """(status, rows or reason): the visual's numbers. status is "OK", "ERROR" or "NOT CHECKED"."""
    if source["kind"] == "pbip":
        port = desktop.port_for(source["path"], source.get("tables", []))
        if port is None:
            return "NOT CHECKED", "open the project in Power BI Desktop to check it, or run it in DAX query view"
        ok, out = desktop.query(port, visual_query(v))
    else:
        ok, out = pbi.query(source["ws"], source["sm"], visual_query(v))
    if ok is None:  # Desktop or PowerShell did not answer: not the visual's fault
        return "NOT CHECKED", out
    if not ok:
        return "ERROR", out
    if not out or all(all(val is None for k, val in r.items() if k.startswith("[m")) for r in out):
        return "ERROR", "the query ran but returned no values"
    return "OK", label(v, out)


def label(v, out):
    """Rows keyed by the plan's names ([m1] -> measure name, 'T'[c] -> c, [@p] -> the date column); periods with
    no values at all are dropped."""
    names = {f"[m{i}]": m.get("name") or f"m{i}" for i, m in enumerate(v["measures"], 1)}
    if v.get("grain"):
        names["[@p]"] = ref(v["fields"][0])[1]
    key = lambda k: names.get(k) or (k.rsplit("[", 1)[-1].rstrip("]") if k.endswith("]") else k)
    return [{key(k): val for k, val in r.items()} for r in out
            if not all(val is None for k, val in r.items() if k.startswith("[m"))]


def run(v, source):
    """(status, detail). Blank or empty results count as ERROR: a visual that shows nothing is not OK."""
    status, out = rows(v, source)
    if status != "OK":
        return status, out
    return "OK", f"{len(out)} rows" + (" (Power BI Desktop)" if source["kind"] == "pbip" else "")
