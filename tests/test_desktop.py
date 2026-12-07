import check
import desktop

V = {"type": "card", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"}]}
SRC = {"kind": "pbip", "path": "/mnt/c/x/Shop.pbip", "tables": ["Product", "Sales"]}


def test_port_matches_file_and_tables(monkeypatch):
    monkeypatch.setattr(desktop, "engines", lambda: [("/mnt/c/x/Other.pbip", 1), ("/mnt/c/x/Shop.pbip", 2)])
    monkeypatch.setattr(desktop, "query", lambda port, dax: (True, [{"[n]": "Sales"}, {"[n]": "Product"}]))
    assert desktop.port_for(SRC["path"], SRC["tables"]) == 2


def test_no_port_when_tables_differ(monkeypatch):
    monkeypatch.setattr(desktop, "engines", lambda: [("/mnt/c/x/Shop.pbip", 2)])
    monkeypatch.setattr(desktop, "query", lambda port, dax: (True, [{"[n]": "Something else"}]))
    assert desktop.port_for(SRC["path"], SRC["tables"]) is None


def test_check_uses_desktop_when_open(monkeypatch):
    monkeypatch.setattr(desktop, "port_for", lambda path, tables: 2)
    monkeypatch.setattr(desktop, "query", lambda port, dax: (True, [{"[m1]": 5}]))
    assert check.run(V, SRC) == ("OK", "1 rows (Power BI Desktop)")


def test_check_not_checked_when_desktop_closed(monkeypatch):
    monkeypatch.setattr(desktop, "port_for", lambda path, tables: None)
    status, why = check.run(V, SRC)
    assert status == "NOT CHECKED" and "open" in why


def test_the_fl_copy_or_the_original_may_be_the_open_twin(monkeypatch):
    monkeypatch.setattr(desktop, "query", lambda port, dax: (True, [{"[n]": "Sales"}, {"[n]": "Product"}]))
    monkeypatch.setattr(desktop, "engines", lambda: [("/mnt/c/x/fl-Shop/Shop.pbip", 7)])
    assert desktop.port_for("/mnt/c/x/Shop.pbip", SRC["tables"]) == 7
    monkeypatch.setattr(desktop, "engines", lambda: [("/mnt/c/x/Shop.pbip", 8)])
    assert desktop.port_for("/mnt/c/x/fl-Shop/Shop.Report", SRC["tables"]) == 8
