import json
import shutil

import check
import pbir
import plan
import sheets
from conftest import FIX

CSV = str(FIX / "shop.csv")


def line(grain):
    return {"type": "line", "title": "t", "fields": ["shop[Order Date]"], "grain": grain,
            "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]}


def test_validate_grain():
    sch = sheets.schema(CSV)
    ok = {"page": "p", "visuals": [line("month")]}
    assert plan.validate(ok, sch, native_ok=False) == []
    bad = {"page": "p", "visuals": [line("week")]}
    assert any("grain" in e for e in plan.validate(bad, sch, native_ok=False))
    not_date = {"page": "p", "visuals": [{**line("month"), "fields": ["shop[Channel]"]}]}
    assert any("date" in e for e in plan.validate(not_date, sch, native_ok=False))


def test_prompt_mentions_grain():
    assert '"grain"' in plan.system_prompt(sheets.schema(CSV), [], [], native_ok=False)


def test_sheets_month_grain():
    status, rows = sheets.run(line("month"), CSV)  # by hand: Jan 410, Feb 235, Mar 205
    assert status == "OK" and [r["s"] for r in rows] == [410, 235, 205]
    assert str(rows[0]["Order Date"]).startswith("2026-01-01")


def test_dax_month_grain_query():
    q = check.visual_query({**line("month"), "fields": ["Sales[Order Date]"],
                            "measures": [{"name": "s", "existing": "Total Sales"}]})
    assert "STARTOFMONTH" not in q and "DATE(YEAR('Sales'[Order Date]), MONTH('Sales'[Order Date]), 1)" in q
    assert q.startswith("EVALUATE") and "[Total Sales]" in q and q.endswith("ORDER BY [@p]")


def project(tmp_path):
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel"):
        (shutil.copytree if (FIX / p).is_dir() else shutil.copy)(FIX / p, tmp_path / p)
    return pbir.copy_project(str(tmp_path / "Shop.pbip"))


def visuals(rdir, page):
    return {v["visual"]["visualType"]: v for v in (json.loads(f.read_text()) for f in
            (rdir / f"definition/pages/{page}/visuals").glob("*/visual.json"))}



def test_top_n_filter(tmp_path):
    rdir = project(tmp_path)
    page = pbir.write_page(rdir, {"page": "p", "visuals": [
        {"type": "bar", "title": "b", "fields": ["Product[Category]"], "top_n": 5,
         "measures": [{"name": "s", "existing": "Total Sales"}]},
        {"type": "line", "title": "l", "fields": ["Sales[Order Date]"], "top_n": 5,
         "measures": [{"name": "s", "existing": "Total Sales"}]}]})
    vs = visuals(rdir, page)
    f = vs["clusteredBarChart"]["filterConfig"]["filters"][0]
    assert f["type"] == "TopN" and f["field"]["Column"]["Property"] == "Category"
    sub = f["filter"]["From"][0]["Expression"]["Subquery"]["Query"]
    assert sub["Top"] == 5 and sub["OrderBy"][0]["Direction"] == 2
    assert sub["OrderBy"][0]["Expression"]["Measure"]["Property"] == "Total Sales"
    assert "filterConfig" not in vs["lineChart"]  # a trend keeps every point


def test_top_n_filter_on_a_report_measure(tmp_path):
    rdir = project(tmp_path)
    page = pbir.write_page(rdir, {"page": "p", "visuals": [
        {"type": "column", "title": "c", "fields": ["Product[Category]"], "top_n": 3,
         "measures": [{"name": "Rows", "agg": "count", "column": "Sales[Amount]"}]}]})
    f = visuals(rdir, page)["clusteredColumnChart"]["filterConfig"]["filters"][0]["filter"]
    q = f["From"][0]["Expression"]["Subquery"]["Query"]
    src = q["OrderBy"][0]["Expression"]["Measure"]["Expression"]["SourceRef"]["Source"]
    assert any(e["Name"] == src and e.get("Schema") == "extension" and e["Entity"] == "Sales" for e in q["From"])


def test_repair_puts_the_only_date_on_a_grain_axis():
    sch = sheets.schema(CSV)
    p = {"page": "p", "visuals": [{**line("month"), "fields": ["shop[Amount]"]}]}
    assert plan.repair(p, sch)["visuals"][0]["fields"] == ["shop[Order Date]"]
    assert plan.validate(p, sch, native_ok=False) == []


def test_repair_does_not_guess_between_two_dates():
    sch = {"tables": [{"table": "t", "columns": [{"name": "Ordered", "type": "dateTime"}, {"name": "Shipped", "type": "dateTime"},
                                                 {"name": "Amount", "type": "int64"}]}], "measures": []}
    v = {"type": "line", "title": "x", "fields": ["t[Amount]"], "grain": "month",
         "measures": [{"name": "s", "agg": "sum", "column": "t[Amount]"}]}
    assert plan.repair({"visuals": [v]}, sch)["visuals"][0]["fields"] == ["t[Amount]"]
    assert plan.repair(None, sch) is None and plan.repair({"visuals": ["x"]}, sch) == {"visuals": ["x"]}


def test_dax_rows_are_labelled_and_blank_periods_dropped(monkeypatch):
    v = {"type": "line", "fields": ["Date[Date]"], "grain": "month",
         "measures": [{"name": "Sales", "existing": "Total Sales"}, {"agg": "count", "column": "Sales[Amount]"}]}
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (True, [
        {"[@p]": "1999-12-01", "[m1]": None, "[m2]": None}, {"[@p]": "2022-01-01", "[m1]": 5, "[m2]": 2}]))
    assert check.rows(v, {"kind": "fabric", "ws": "w", "sm": "s"}) == ("OK", [{"Date": "2022-01-01", "Sales": 5, "m2": 2}])
    v2 = {"type": "bar", "fields": ["Product[Category]"], "measures": [{"name": "Sales", "existing": "Total Sales"}]}
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (True, [{"Product[Category]": "Bikes", "[m1]": 9}]))
    assert check.rows(v2, {"kind": "fabric", "ws": "w", "sm": "s"}) == ("OK", [{"Category": "Bikes", "Sales": 9}])
