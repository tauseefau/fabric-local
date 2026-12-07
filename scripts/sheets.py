"""Excel and CSV files as a source: describe them and check neutral measures with DuckDB, on this PC.

A CSV is one table named after the file; each .xlsx sheet is a table named after the sheet. Only neutral measures
(agg over a column) can be checked here: DAX needs a Power BI engine.
"""
import html
import re
import zipfile
from pathlib import Path

from plan import ref

TYPES = [("TIMESTAMP", "dateTime"), ("DATE", "dateTime"), ("INT", "int64"), ("DOUBLE", "double"), ("DECIMAL", "double"),
         ("FLOAT", "double"), ("BOOL", "boolean")]
SQL_AGG = {"sum": "SUM({})", "count": "COUNT({})", "distinctcount": "COUNT(DISTINCT {})", "average": "AVG({})",
           "min": "MIN({})", "max": "MAX({})"}


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _id(s):
    return '"' + str(s).replace('"', '""') + '"'


def _sources(path):
    """{table name: DuckDB table expression} for a .csv or each sheet of an .xlsx."""
    p = Path(path)
    if p.suffix.lower() == ".csv":
        return {p.stem: f"read_csv({_lit(p)})"}
    with zipfile.ZipFile(p) as z:  # sheet names, without asking DuckDB's excel extension for a list it lacks
        names = re.findall(r'<sheet\b[^>]*\bname="([^"]+)"', z.read("xl/workbook.xml").decode("utf-8"))
    names = [html.unescape(n) for n in names]
    return {n: f"read_xlsx({_lit(p)}, sheet={_lit(n)})" for n in names}


def _con(path):
    import duckdb
    con = duckdb.connect()
    if Path(path).suffix.lower() != ".csv":
        con.execute("INSTALL excel; LOAD excel")  # downloads once; needs internet the first time
    return con


def schema(path):
    """Same shape as pbi.schema(): tables with typed columns, no measures."""
    con, tables = _con(path), []
    for name, src in _sources(path).items():
        cols = con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()
        tables.append({"table": name, "columns": [
            {"name": c[0], "type": next((t for k, t in TYPES if k in c[1].upper()), "string")} for c in cols]})
    return {"tables": tables, "measures": []}


def run(v, path):
    """("OK", rows) | ("ERROR", text) | ("NOT CHECKED", why) for one planned visual, like check.run."""
    if any("agg" not in m for m in v["measures"]):
        return "NOT CHECKED", "DAX or model measures can't run on a spreadsheet"
    refs = [ref(f) for f in v["fields"]] + [ref(m["column"]) for m in v["measures"]] + \
           [ref(m["filter"]["column"]) for m in v["measures"] if m.get("filter")]
    if len({t for t, _ in refs}) != 1:
        return "NOT CHECKED", "fields come from different sheets, which have no relationship here"
    src = _sources(path)[refs[0][0]]
    grain = v.get("grain")
    sel = [(f"CAST(date_trunc('{grain}', {_id(c)}) AS DATE)" if grain else _id(c)) + f" AS {_id(c)}"
           for _, c in map(ref, v["fields"])]
    params = []
    for i, m in enumerate(v["measures"], 1):
        expr = SQL_AGG[m["agg"]].format(_id(ref(m["column"])[1]))
        if m.get("filter"):
            expr += f" FILTER (WHERE {_id(ref(m['filter']['column'])[1])} = ?)"
            params.append(str(m["filter"]["value"]))
        sel.append(f"{expr} AS {_id(m.get('name') or f'm{i}')}")
    sql = f"SELECT {', '.join(sel)} FROM {src}"
    if v["fields"]:
        order = "1 ASC" if v["type"] == "line" else f"{len(v['fields']) + 1} DESC"  # a trend reads left to right
        sql += f" GROUP BY ALL ORDER BY {order} LIMIT {int(v.get('top_n') or 1000)}"
    try:
        cur = _con(path).execute(sql, params)
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    except Exception as e:  # DuckDB raises many types; the message is what the analyst needs
        return "ERROR", str(e).splitlines()[0]
    if not rows:
        return "ERROR", "the query ran but returned no rows"
    return "OK", rows
