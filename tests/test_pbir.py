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
