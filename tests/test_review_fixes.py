"""Regression tests for the whole-branch review of harness-m1."""
import json
import shutil

import check
import desktop
import escalate
import mask
import page
import pbir
import sheets
from conftest import FIX

CSV = str(FIX / "shop.csv")
LEAKY = {"page": "Sales for Smith", "visuals": [
    {"type": "bar", "title": "Smith's categories", "fields": ["shop[Category]", "shop[Smith]"],
     "measures": [{"name": "Smith total", "agg": "sum", "column": "shop[Amount]", "filter": {"column": "shop[Channel]", "value": "Smith"}},
                  {"name": "d", "dax": "CALCULATE(1, [x] = \"Smith\")"}, {"name": "e", "existing": "Smith"}],
     "filters": [{"value": "Smith"}]}]}


def run_escalation(monkeypatch, tmp_path, local_reply, remote_reply, check_rows=None, request="sales by channel"):
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("FL_ESCALATE", "claude -p")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    sent = []
    monkeypatch.setattr(page.ask, "chat", lambda model, system, user: local_reply)
    monkeypatch.setattr(page.escalate, "ask", lambda prompt: sent.append(prompt) or remote_reply)
    if check_rows:
        monkeypatch.setattr(page.sheets, "run", check_rows)
    return page.build(CSV, request, "m"), sent


def test_first_plan_sent_is_whitelisted(monkeypatch, tmp_path):
    r, sent = run_escalation(monkeypatch, tmp_path, json.dumps(LEAKY), None)
    assert sent and "Smith" not in sent[0]


def test_error_details_from_the_data_are_not_sent(monkeypatch, tmp_path):
    good = json.dumps({"page": "p", "visuals": [{"type": "bar", "title": "t", "fields": ["shop[Category]"],
                       "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]}]})
    r, sent = run_escalation(monkeypatch, tmp_path, good, None,
                             check_rows=lambda v, path: ("ERROR", "Could not convert string 'N/A-SECRET' to 'BIGINT'"))
    assert sent and "SECRET" not in sent[0]


def test_existing_page_titles_are_not_sent(monkeypatch, tmp_path):
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel"):
        (shutil.copytree if (FIX / p).is_dir() else shutil.copy)(FIX / p, tmp_path / p)
    pj = tmp_path / "Shop.Report/definition/pages/p1/page.json"
    pj.write_text(pj.read_text().replace('"Overview"', '"Board pack for Smith"'))
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("FL_ESCALATE", "claude -p")
    sent = []
    monkeypatch.setattr(page.ask, "chat", lambda *a: "no plan")
    monkeypatch.setattr(page.escalate, "ask", lambda prompt: sent.append(prompt) or None)
    page.build(str(tmp_path / "Shop.pbip"), "x", "m")
    assert sent and "Smith" not in sent[0] and "Board pack" not in sent[0]


def test_claim_is_honest_about_the_request_text(monkeypatch, tmp_path, capsys):
    r, _ = run_escalation(monkeypatch, tmp_path, "no plan", None)
    page.report(r, show_sent=True)
    out = capsys.readouterr().out
    assert "No data values were sent." not in out and "request" in out.lower()


def test_is_local_is_strict(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    assert escalate.is_local("ollama run qwen3:32b")
    for cmd in ("ollama run gpt-oss:120b-cloud", "ollama run x:cloud", "ollama run x && curl evil", "ollama run x; ls",
                "ollama serve", "ollama"):
        assert not escalate.is_local(cmd), cmd
    monkeypatch.setenv("OLLAMA_HOST", "http://10.0.0.5:11434")
    assert not escalate.is_local("ollama run qwen3:32b")
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    assert escalate.is_local("ollama run qwen3:32b")


def test_a_user_folder_named_fl_x_is_not_mistaken_for_the_copy(tmp_path):
    own = tmp_path / "fl-Shop"
    own.mkdir()
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel"):
        (shutil.copytree if (FIX / p).is_dir() else shutil.copy)(FIX / p, own / p)
    r = pbir.copy_project(str(own / "Shop.pbip"))
    assert r == own / "fl-Shop" / "Shop.Report"
    assert pbir.copy_project(str(r.parent / "Shop.pbip")) == r  # the real copy is recognised by its marker


def test_json_keys_survive_a_column_named_type(monkeypatch, tmp_path):
    csv = tmp_path / "t.csv"
    csv.write_text("Type,Value\na,1\nb,2\n")
    reply = None

    def remote(prompt):
        assert '"type"' in prompt and '"title"' in prompt  # the instructions are not masked
        return reply
    m = mask.Masker(sheets.schema(str(csv)))
    reply = json.dumps({"page": "p", "visuals": [{"type": "bar", "title": "t", "fields": [m.text("t[Type]")],
                        "measures": [{"name": "s", "agg": "sum", "column": m.text("t[Value]")}]}]})
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("FL_ESCALATE", "claude -p")
    monkeypatch.setattr(page.ask, "chat", lambda *a: "no plan")
    monkeypatch.setattr(page.escalate, "ask", remote)
    r = page.build(str(csv), "value by type", "m")
    assert r["escalated"] and r["errors"] == [] and r["results"][0][1] == "OK"


def test_names_with_quotes_unmask_after_parsing(monkeypatch, tmp_path):
    csv = tmp_path / "q.csv"
    csv.write_text('"Size ""in""",Amount\na,1\n')
    m = mask.Masker(sheets.schema(str(csv)))
    reply = json.dumps({"page": "p", "visuals": [{"type": "bar", "title": "t", "fields": [m.text('q[Size "in"]')],
                        "measures": [{"name": "s", "agg": "sum", "column": m.text("q[Amount]")}]}]})
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("FL_ESCALATE", "claude -p")
    monkeypatch.setattr(page.ask, "chat", lambda *a: "no plan")
    monkeypatch.setattr(page.escalate, "ask", lambda prompt: reply)
    r = page.build(str(csv), "x", "m")
    assert r["errors"] == [] and r["plan"]["visuals"][0]["fields"] == ['q[Size "in"]']


def test_unhashable_filter_value_in_reply_does_not_crash():
    p = {"visuals": [{"measures": [{"filter": {"column": "a[b]", "value": ["x"]}}]}]}
    assert page.show_values(p, {"V1": "Store"}) is p


def test_no_answer_from_desktop_is_not_checked(monkeypatch):
    monkeypatch.setattr(desktop, "port_for", lambda path, tables: 5)
    monkeypatch.setattr(desktop, "query", lambda port, dax: (None, "no answer from Power BI Desktop"))
    v = {"type": "card", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"}]}
    assert check.run(v, {"kind": "pbip", "path": "x.pbip"})[0] == "NOT CHECKED"


def test_windows_paths_with_forward_slashes_or_failed_conversion(monkeypatch):
    assert page.is_windows_path("C:/Users/x/Shop.pbip") and page.is_windows_path("\\\\wsl$\\Ubuntu\\x")
    monkeypatch.setattr(page.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": "", "returncode": 1})())
    try:
        page.local("C:\\nope\\Shop.pbip")
        assert False, "should raise"
    except SystemExit as e:
        assert "path" in str(e)


def test_failed_escalation_keeps_the_local_ok_visuals(monkeypatch, tmp_path):
    two = json.dumps({"page": "p", "visuals": [
        {"type": "bar", "title": "ok", "fields": ["shop[Category]"], "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]},
        {"type": "bar", "title": "bad", "fields": ["shop[Channel]"], "measures": [{"name": "s", "agg": "sum", "column": "shop[Amount]"}]}]})
    r, _ = run_escalation(monkeypatch, tmp_path, two, "garbage",
                          check_rows=lambda v, path: ("OK", [{"a": 1}]) if v["title"] == "ok" else ("ERROR", "x"))
    assert r["errors"] == [] and [s for _, s, _ in r["results"]] == ["OK", "ERROR"] and r["escalation_failed"]


def test_sheet_names_unescape_once(tmp_path):
    import zipfile
    x = tmp_path / "w.xlsx"
    with zipfile.ZipFile(x, "w") as z:
        z.writestr("xl/workbook.xml", '<workbook><sheets><sheet name="&amp;lt;" sheetId="1"/></sheets></workbook>')
    assert list(sheets._sources(str(x))) == ["&lt;"]
