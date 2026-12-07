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
    return "OK", out


def run(v, source):
    """(status, detail). Blank or empty results count as ERROR: a visual that shows nothing is not OK."""
    status, out = rows(v, source)
    if status != "OK":
        return status, out
    return "OK", f"{len(out)} rows" + (" (Power BI Desktop)" if source["kind"] == "pbip" else "")
