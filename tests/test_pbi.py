import pbi
from conftest import FIX


def test_relationships_from_fixture():
    parts = pbi.pbip_parts(str(FIX / "Shop.Report"))
    assert pbi.relationships(parts) == [{"from_table": "Sales", "from_column": "ProductKey",
                                          "to_table": "Product", "to_column": "ProductKey", "active": True}]


def test_relationships_quoted_names_and_auto_date_skipped():
    tmdl = ("relationship a\n\tisActive: false\n\tfromColumn: 'P  L March 2021'.Sku\n\ttoColumn: May-2022.Sku\n\n"
            "relationship b\n\tfromColumn: Sales.Date\n\ttoColumn: LocalDateTable_05ea.Date\n")
    assert pbi.relationships({"definition/relationships.tmdl": tmdl}) == [
        {"from_table": "P  L March 2021", "from_column": "Sku", "to_table": "May-2022", "to_column": "Sku", "active": False}]


def test_schema_of_fixture_keeps_shape_and_adds_format():
    sch = pbi.schema(pbi.pbip_parts(str(FIX / "Shop.pbip")))
    assert [t["table"] for t in sch["tables"]] == ["Product", "Sales"]
    assert [c["name"] for c in sch["tables"][1]["columns"]] == ["Order Date", "Channel", "Amount", "ProductKey"]
    m = sch["measures"][0]
    assert (m["name"], m["expression"], m["format"]) == ("Total Sales", "SUM(Sales[Amount])", "#,0")
