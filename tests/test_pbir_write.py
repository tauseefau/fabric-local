import json
import shutil

import pbir
from conftest import FIX

PLAN = {"page": "Overview", "visuals": [
    {"type": "card", "title": "Sales", "fields": [], "measures": [{"name": "Sales", "existing": "Total Sales"}]},
    {"type": "bar", "title": "By category", "fields": ["Product[Category]"], "top_n": 5,
     "measures": [{"name": "Amount sum", "agg": "sum", "column": "Sales[Amount]"}]},
    {"type": "line", "title": "Trend", "fields": ["Sales[Order Date]"],
     "measures": [{"name": "Sales", "existing": "Total Sales"}]}]}


def project(tmp_path):
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel"):
        (shutil.copytree if (FIX / p).is_dir() else shutil.copy)(FIX / p, tmp_path / p)
    return tmp_path / "Shop.pbip"


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def test_copy_once_and_never_touch_the_original(tmp_path):
    src = project(tmp_path)
    before = (tmp_path / "Shop.Report/definition/pages/pages.json").read_bytes()
    r1 = pbir.copy_project(str(src))
    assert r1 == tmp_path / "fl-Shop" / "Shop.Report" and (tmp_path / "fl-Shop/Shop.pbip").is_file()
    pbir.write_page(r1, PLAN)
    assert pbir.copy_project(str(src)) == r1
    assert (tmp_path / "Shop.Report/definition/pages/pages.json").read_bytes() == before


def test_page_visuals_and_bindings(tmp_path):
    rdir = pbir.copy_project(str(project(tmp_path)))
    name = pbir.write_page(rdir, PLAN)
    order = load(rdir / "definition/pages/pages.json")["pageOrder"]
    assert order == ["p1", name] and len(name) == 20
    page = load(rdir / f"definition/pages/{name}/page.json")
    assert page["displayName"] == "Overview (fl)"  # "Overview" already exists
    vis = {v["visual"]["visualType"]: v for v in
           (load(f) for f in (rdir / f"definition/pages/{name}/visuals").glob("*/visual.json"))}
    assert set(vis) == {"card", "clusteredBarChart", "lineChart"}
    bar = vis["clusteredBarChart"]["visual"]["query"]["queryState"]
    assert bar["Category"]["projections"][0]["queryRef"] == "Product.Category"
    y = bar["Y"]["projections"][0]["field"]["Measure"]
    assert y["Expression"]["SourceRef"] == {"Schema": "extension", "Entity": "Sales"} and y["Property"] == "Amount sum"
    card = vis["card"]["visual"]["query"]["queryState"]["Values"]["projections"][0]["field"]["Measure"]
    assert card["Expression"]["SourceRef"] == {"Entity": "Sales"} and card["Property"] == "Total Sales"
    ext = load(rdir / "definition/reportExtensions.json")
    assert ext["entities"] == [{"name": "Sales", "measures": [
        {"name": "Amount sum", "dataType": "Double", "expression": "SUM('Sales'[Amount])"}]}]
    for v in vis.values():  # inside the 1280x720 page, no overlaps checked by area sum
        pos = v["position"]
        assert pos["x"] + pos["width"] <= 1280 and pos["y"] + pos["height"] <= 720
    assert pbir.read_pages(rdir)[1]["title"] == "Overview (fl)"  # the reader understands what the writer wrote


def test_second_page_keeps_existing_extension_measures(tmp_path):
    rdir = pbir.copy_project(str(project(tmp_path)))
    pbir.write_page(rdir, PLAN)
    pbir.write_page(rdir, {"page": "More", "visuals": [{"type": "card", "title": "n", "fields": [],
                    "measures": [{"name": "Rows", "agg": "count", "column": "Sales[Amount]"}]}]})
    names = [m["name"] for e in load(rdir / "definition/reportExtensions.json")["entities"] for m in e["measures"]]
    assert names == ["Amount sum", "Rows"]
    assert len(load(rdir / "definition/pages/pages.json")["pageOrder"]) == 3


def test_report_measure_data_types_are_ones_pbir_allows(tmp_path):
    # PrimitiveTypeName enum of reportExtension/1.0.0/schema.json; "Int64" made Desktop refuse to open the report
    allowed = {"Binary", "Boolean", "Date", "DateTime", "DateTimeZone", "Decimal", "Double", "Duration", "Integer",
               "Json", "None", "Null", "Text", "Time", "Variant"}
    rdir = pbir.copy_project(str(project(tmp_path)))
    pbir.write_page(rdir, {"page": "x", "visuals": [{"type": "card", "title": "n", "fields": [], "measures": [
        {"name": "Rows", "agg": "count", "column": "Sales[Amount]"},
        {"name": "Kinds", "agg": "distinctcount", "column": "Sales[Channel]"},
        {"name": "Avg", "agg": "average", "column": "Sales[Amount]"}]}]})
    types = {m["dataType"] for e in load(rdir / "definition/reportExtensions.json")["entities"] for m in e["measures"]}
    assert types <= allowed and "Integer" in types


def test_copy_of_a_copy_is_the_copy_itself(tmp_path):
    r1 = pbir.copy_project(str(project(tmp_path)))
    assert pbir.copy_project(str(r1.parent / "Shop.pbip")) == r1
    assert not (r1.parent / "fl-Shop").exists()
