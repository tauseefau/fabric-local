import mask
import pbi
from conftest import FIX

SCH = pbi.schema(pbi.pbip_parts(str(FIX / "Shop.pbip")))
PREFIX = {"tables": [{"table": "Sales", "columns": [{"name": "Sales Amount", "type": "decimal"},
                                                   {"name": "Sales", "type": "string"}]}],
          "measures": [{"table": "Sales", "name": "Sales Total", "expression": "1"}]}


def test_roundtrip_prefix_names():
    m = mask.Masker(PREFIX)
    s = "SUM('Sales'[Sales Amount]) / [Sales Total] by Sales[Sales]"
    assert "Sales" not in m.text(s)
    assert m.unmask(m.text(s)) == s


def test_tokens_are_stable_and_numbered_in_schema_order():
    m = mask.Masker(SCH)
    assert m.text("Product[Category]") == "T1[C2]"
    assert m.text("[Total Sales]") == "[M1]"
    assert m.unmask("T2[C5] and [M1]") == "Sales[Amount] and [Total Sales]"  # tables sorted; one C per column name


def test_unmask_does_not_touch_longer_tokens():
    m = mask.Masker(SCH)
    assert m.unmask("T12 C21 M10") == "T12 C21 M10"


def test_schema_text_has_roles_not_names():
    t = mask.Masker(SCH).schema_text()
    for name in ("Order Date", "Product", "Category", "Total Sales", "SUM("):
        assert name not in t
    assert "T2[C3]: date" in t and "T2[C5]: number" in t and "T1[C2]: category" in t and "[M1]: measure" in t


def test_mapping_lists_every_name_with_token_and_role():
    rows = mask.Masker(SCH).mapping()
    assert ("Sales[Order Date]", "T2[C3]", "date") in rows
    assert ("[Total Sales]", "[M1]", "measure") in rows
    assert ("Product", "T1", "table") in rows


def test_json_plan_and_apostrophes_leak_no_names():
    import json
    m = mask.Masker(SCH)
    s = json.dumps({"page": "Don't repeat: Sales by Category", "visuals": [
        {"type": "bar", "title": "it's sales by category", "fields": ["Product[Category]"],
         "measures": [{"name": "Total Sales", "existing": "Total Sales"}, {"agg": "sum", "column": "Sales[Amount]"}]}]})
    t = m.text(s)
    for name in ("Product", "Category", "Total Sales", "Amount", "Sales"):
        assert name.lower() not in t.lower(), name
    assert m.unmask(t).lower() == s.lower()
