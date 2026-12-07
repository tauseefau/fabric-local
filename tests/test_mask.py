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
    assert m.unmask("T2[C4] and [M1]") == "Sales[Amount] and [Total Sales]"  # Sales is T2: tables are sorted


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
