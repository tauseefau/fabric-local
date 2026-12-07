import sheets
from conftest import FIX

CSV = str(FIX / "shop.csv")
# by hand: Bags 450, Shoes 250, Hats 100, Socks 50; Online Bags 175; 20 rows, 4 categories


def test_schema_of_csv():
    sch = sheets.schema(CSV)
    assert sch["measures"] == []
    assert sch["tables"] == [{"table": "shop", "columns": [
        {"name": "Order Date", "type": "dateTime"}, {"name": "Channel", "type": "string"},
        {"name": "Category", "type": "string"}, {"name": "Amount", "type": "int64"}]}]


def test_top_3_categories_by_sum():
    v = {"type": "bar", "fields": ["shop[Category]"], "top_n": 3,
         "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]}
    status, rows = sheets.run(v, CSV)
    assert status == "OK"
    assert [(r["Category"], r["s"]) for r in rows] == [("Bags", 450), ("Shoes", 250), ("Hats", 100)]


def test_card_with_filter_count_and_distinct():
    v = {"type": "card", "fields": [], "measures": [
        {"name": "online bags", "agg": "sum", "column": "shop[Amount]", "filter": {"column": "shop[Category]", "value": "Bags'; DROP"}},
        {"name": "rows", "agg": "count", "column": "shop[Amount]"},
        {"name": "kinds", "agg": "distinctcount", "column": "shop[Category]"}]}
    status, rows = sheets.run(v, CSV)
    assert status == "OK" and rows == [{"online bags": None, "rows": 20, "kinds": 4}]
    v["measures"][0]["filter"]["value"] = "Bags"
    v["measures"][0]["column"] = "shop[Amount]"
    assert sheets.run(v, CSV)[1][0]["online bags"] == 450


def test_dax_and_existing_measures_are_not_checked():
    for m in ({"name": "x", "dax": "1"}, {"name": "x", "existing": "Total"}):
        v = {"type": "card", "fields": [], "measures": [m]}
        assert sheets.run(v, CSV)[0] == "NOT CHECKED"


def test_line_is_in_date_order():
    v = {"type": "line", "fields": ["shop[Order Date]"], "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]}
    status, rows = sheets.run(v, CSV)
    dates = [r["Order Date"] for r in rows]
    assert status == "OK" and dates == sorted(dates) and len(dates) == 20
