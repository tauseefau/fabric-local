import pbi
import pbir
import plan
from conftest import FIX

SCH = pbi.schema(pbi.pbip_parts(str(FIX / "Shop.pbip")))


def good():
    return {"page": "Overview 2", "visuals": [
        {"type": "card", "title": "Sales", "fields": [], "measures": [{"name": "Sales", "existing": "Total Sales"}]},
        {"type": "bar", "title": "By category", "fields": ["Product[Category]"],
         "measures": [{"name": "Amount", "agg": "sum", "column": "Sales[Amount]", "filter": None}], "top_n": 5}]}


def test_ref_with_spaces_and_brackets():
    assert plan.ref("P  L March 2021[Amount]") == ("P  L March 2021", "Amount")
    assert plan.ref("Sales[Recorded Sales (INR)]") == ("Sales", "Recorded Sales (INR)")


def test_parse_json_inside_prose():
    assert plan.parse('Here:\n```json\n{"page": "x", "visuals": []}\n```\nDone.')["page"] == "x"
    assert plan.parse("no json here") is None
    assert plan.parse('{"page": "x", "visuals": [}') is None


def test_validate_accepts_good_plan():
    assert plan.validate(good(), SCH, native_ok=False) == []


def test_validate_flags_unknown_field_and_native():
    p = {"page": "x", "visuals": [{"type": "bar", "title": "t", "fields": ["Sales[Nope]"],
         "measures": [{"name": "m", "dax": "1"}], "top_n": 5}]}
    errs = plan.validate(p, SCH, native_ok=False)
    assert any("Sales[Nope]" in e for e in errs) and any("dax" in e for e in errs)
    assert not any("dax" in e for e in plan.validate(p, SCH, native_ok=True))


def test_validate_flags_shape_errors():
    p = good()
    p["visuals"][0]["fields"] = ["Product[Category]"]           # card with fields
    p["visuals"][1]["type"] = "radar"                          # unknown type
    p["visuals"][1]["measures"][0]["agg"] = "median"           # unknown agg
    p["visuals"].append({"type": "line", "title": "x", "fields": ["Sales[Order Date]"],
                         "measures": [{"name": "m", "existing": "Nope"}]})  # unknown measure
    errs = " | ".join(plan.validate(p, SCH, native_ok=False))
    for word in ("card", "radar", "median", "Nope"):
        assert word in errs
    assert plan.validate({"page": "x"}, SCH, native_ok=False)  # no visuals


def test_measure_dax_quoting():
    m = {"name": "m", "agg": "sum", "column": "P  L March 2021[Amount]",
         "filter": {"column": "P  L March 2021[Channel]", "value": 'Say "hi"'}}
    assert plan.measure_dax(m) == \
        "CALCULATE(SUM('P  L March 2021'[Amount]), 'P  L March 2021'[Channel] = \"Say \"\"hi\"\"\")"
    assert plan.measure_dax({"name": "x", "existing": "Recorded Sales (INR)"}) == "[Recorded Sales (INR)]"
    assert plan.measure_dax({"name": "x", "agg": "count", "column": "O'Brien[Id]"}) == "COUNT('O''Brien'[Id])"
    assert plan.measure_dax({"name": "x", "dax": "DIVIDE(1, 2)"}) == "DIVIDE(1, 2)"


def test_system_prompt_lists_design():
    s = plan.system_prompt(SCH, pbi.relationships(pbi.pbip_parts(str(FIX / "Shop.pbip"))),
                           pbir.read_pages(FIX / "Shop.Report"))
    for want in ("Sales[Order Date]: dateTime", "[Total Sales]", "Sales[ProductKey] -> Product[ProductKey]",
                 "Overview: card", "JSON"):
        assert want in s


def test_validate_reports_bad_shapes_without_crashing():
    p = {"page": "x", "visuals": ["a bar chart", {"type": "bar", "title": "t", "fields": "Product[Category]",
                                                   "measures": ["Total Sales"]}]}
    errs = plan.validate(p, SCH, native_ok=False)
    assert len(errs) >= 3


def test_parse_strips_brackets_from_existing_measure_names():
    p = plan.parse('{"page": "x", "visuals": [{"type": "card", "title": "t", "fields": [], '
                   '"measures": [{"name": "s", "existing": "[Total Sales]"}]}]}')
    assert p["visuals"][0]["measures"][0]["existing"] == "Total Sales"
    assert plan.validate(p, SCH, native_ok=False) == []
