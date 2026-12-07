import check


def test_card_query():
    v = {"type": "card", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"},
                                                    {"name": "n", "agg": "count", "column": "Sales[Amount]"}]}
    assert check.visual_query(v) == "EVALUATE ROW(\"m1\", [Total Sales], \"m2\", COUNT('Sales'[Amount]))"


def test_bar_query_top_n_and_quoting():
    v = {"type": "bar", "fields": ["P  L March 2021[Category]"], "top_n": 5,
         "measures": [{"name": "s", "agg": "sum", "column": "P  L March 2021[Amount]"}]}
    assert check.visual_query(v) == ("EVALUATE TOPN(5, SUMMARIZECOLUMNS('P  L March 2021'[Category], "
                                     "\"m1\", SUM('P  L March 2021'[Amount])), [m1], DESC) ORDER BY [m1] DESC")


def test_no_top_n_uses_1000():
    v = {"type": "line", "fields": ["Sales[Order Date]"], "top_n": None, "measures": [{"name": "s", "existing": "X"}]}
    q = check.visual_query(v)
    assert q.startswith("EVALUATE TOPN(1000, SUMMARIZECOLUMNS('Sales'[Order Date], ") and q.endswith("ORDER BY 'Sales'[Order Date]")


def test_pbip_source_is_not_checked_when_desktop_is_closed(monkeypatch):
    monkeypatch.setattr(check.desktop, "port_for", lambda path, tables: None)
    v = {"type": "card", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"}]}
    status, why = check.run(v, {"kind": "pbip", "path": "x.pbip"})
    assert status == "NOT CHECKED" and "Desktop" in why


def test_fabric_results(monkeypatch):
    v = {"type": "card", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"}]}
    src = {"kind": "fabric", "ws": "w", "sm": "s"}
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (True, [{"[m1]": 5}]))
    assert check.run(v, src) == ("OK", "1 rows")
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (True, [{"[m1]": None}]))
    assert check.run(v, src)[0] == "ERROR"
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (True, []))
    assert check.run(v, src)[0] == "ERROR"
    monkeypatch.setattr(check.pbi, "query", lambda ws, sm, dax: (False, "column not found"))
    assert check.run(v, src) == ("ERROR", "column not found")
