"""Run each planned visual's query on its source before it goes into a report: OK, ERROR or NOT CHECKED."""
import pbi
from plan import b, measure_dax, q, ref


def visual_query(v):
    """The DAX query a visual would run: a ROW for a card, else its fields and measures, biggest first."""
    ms = ", ".join(f'"m{i}", {measure_dax(m)}' for i, m in enumerate(v["measures"], 1))
    if v["type"] == "card":
        return f"EVALUATE ROW({ms})"
    cols = ", ".join(q(t) + b(c) for t, c in map(ref, v["fields"]))
    return f"EVALUATE TOPN({v.get('top_n') or 1000}, SUMMARIZECOLUMNS({cols}, {ms}), [m1], DESC)"


def run(v, source):
    """(status, detail). Blank or empty results count as ERROR: a visual that shows nothing is not OK."""
    if source["kind"] == "pbip":
        return "NOT CHECKED", "local project: run it in Power BI Desktop (DAX query view)"
    ok, rows = pbi.query(source["ws"], source["sm"], visual_query(v))
    if not ok:
        return "ERROR", rows
    if not rows or all(all(val is None for k, val in r.items() if k.startswith("[m")) for r in rows):
        return "ERROR", "the query ran but returned no values"
    return "OK", f"{len(rows)} rows"
