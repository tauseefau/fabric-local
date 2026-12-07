"""Run each planned visual's query on its source before it goes into a report: OK, ERROR or NOT CHECKED."""
import desktop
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
    where = ""
    if source["kind"] == "pbip":
        port = desktop.port_for(source["path"], source.get("tables", []))
        if port is None:
            return "NOT CHECKED", "open the project in Power BI Desktop to check it, or run it in DAX query view"
        ok, rows = desktop.query(port, visual_query(v))
        where = " (Power BI Desktop)"
    else:
        ok, rows = pbi.query(source["ws"], source["sm"], visual_query(v))
    if not ok:
        return "ERROR", rows
    if not rows or all(all(val is None for k, val in r.items() if k.startswith("[m")) for r in rows):
        return "ERROR", "the query ran but returned no values"
    return "OK", f"{len(rows)} rows{where}"
