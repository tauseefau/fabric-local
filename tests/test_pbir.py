import pbir
from conftest import FIX


def test_report_dir_from_any_project_path():
    want = FIX / "Shop.Report"
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel", "Shop.Report/"):
        assert pbir.report_dir(str(FIX / p)) == want


def test_read_pages_fixture():
    pages = pbir.read_pages(pbir.report_dir(str(FIX / "Shop.pbip")))
    assert pages == [{"name": "p1", "title": "Overview",
                      "visuals": [{"type": "card", "fields": ["Sales[Total Sales]"]}]}]


def test_read_pages_skips_fields_it_cannot_name_and_works_without_page_order(tmp_path):
    import json
    import shutil
    shutil.copytree(FIX / "Shop.Report", tmp_path / "Shop.Report")
    pages = tmp_path / "Shop.Report/definition/pages"
    (pages / "pages.json").write_text("{}")
    vj = pages / "p1/visuals/v1/visual.json"
    v = json.loads(vj.read_text())
    v["visual"]["query"]["queryState"]["Values"]["projections"].append(
        {"field": {"Aggregation": {"Expression": {"Column": {"Expression": {"SourceRef": {"Entity": "Sales"}},
                                                            "Property": "Amount"}}, "Function": 0}}})
    vj.write_text(json.dumps(v))
    got = pbir.read_pages(tmp_path / "Shop.Report")
    assert got[0]["visuals"][0]["fields"] == ["Sales[Total Sales]", "Sales[Amount]"]
