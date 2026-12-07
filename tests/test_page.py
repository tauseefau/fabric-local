import json
import shutil

import page
import pbir
from conftest import FIX

CSV = str(FIX / "shop.csv")
GOOD = json.dumps({"page": "Shop overview", "visuals": [
    {"type": "bar", "title": "Top categories", "fields": ["shop[Category]"], "top_n": 3,
     "measures": [{"name": "Sales", "agg": "sum", "column": "shop[Amount]", "filter": {"column": "shop[Channel]", "value": "Online"}}]}]})
BAD = ('{"page": "x", "visuals": [{"type": "bar", "title": "t", "fields": ["shop[Nope]"], "measures": [{"name": "s", '
       '"agg": "sum", "column": "shop[Amount]", "filter": {"column": "shop[Channel]", "value": "Store"}}]}]}')


def fake(monkeypatch, local_reply, remote_reply=None, target="claude -p"):
    sent = []
    monkeypatch.setattr(page.ask, "chat", lambda model, system, user: local_reply)
    if target:
        monkeypatch.setenv("FL_ESCALATE", target)
    else:
        monkeypatch.delenv("FL_ESCALATE", raising=False)
    monkeypatch.setattr(page.escalate, "ask", lambda prompt: sent.append(prompt) or remote_reply)
    return sent


def test_local_plan_ok_needs_no_escalation(monkeypatch, tmp_path):
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    sent = fake(monkeypatch, GOOD)
    r = page.build(CSV, "top categories online", "m", share_names=False, write=False)
    assert not r["escalated"] and sent == [] and r["sent"] is None
    assert r["results"][0][1] == "OK" and r["rows"][0][0] == {"Category": "Bags", "Sales": 175}  # Online: Bags 175, Shoes 170, Socks 45


def test_bad_local_plan_escalates_masked_and_logs_exactly(monkeypatch, tmp_path):
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    masked_good = None

    def remote(prompt):
        nonlocal masked_good
        return masked_good
    sent = fake(monkeypatch, BAD, None)
    import mask
    import sheets
    m = mask.Masker(sheets.schema(CSV))
    masked_good = m.text(GOOD.replace('"Online"', '"V1"'))  # what a remote model would answer, with the value token
    monkeypatch.setattr(page.escalate, "ask", lambda prompt: sent.append(prompt) or masked_good)
    r = page.build(CSV, "top categories by sales for one channel", "m", share_names=False, write=False)
    assert r["escalated"] and r["errors"] == [] and r["results"][0][1] == "OK"
    assert r["plan"]["visuals"][0]["measures"][0]["filter"]["value"] == "Store"  # V1 restored locally
    text = sent[0]
    for name in ("shop", "Category", "Amount", "Channel", "Order Date"):
        assert name.lower() not in text.lower(), name
    assert "V1" in text
    for value in ("Store", "Shoes", "Bags", "170", "450"):  # no filter value, no data values from the rows
        assert value not in text
    rec = json.loads((tmp_path / "escalations.jsonl").read_text().splitlines()[-1])
    assert rec["sent"] == text and rec["masked"] is True and rec["reply_ok"] is True
    assert ["shop[Category]", "T1[C3]", "category"] in rec["mapping"]


def test_no_target_no_page_and_says_why(monkeypatch, tmp_path):
    fake(monkeypatch, BAD, target=None)
    r = page.build(CSV, "x", "m", share_names=False, write=True)
    assert r["page"] is None and any("shop[Nope]" in e for e in r["errors"]) and not r["escalated"]


def test_error_visuals_are_not_written(monkeypatch, tmp_path):
    for p in ("Shop.pbip", "Shop.Report", "Shop.SemanticModel"):
        (shutil.copytree if (FIX / p).is_dir() else shutil.copy)(FIX / p, tmp_path / p)
    two = json.dumps({"page": "New", "visuals": [
        {"type": "card", "title": "good", "fields": [], "measures": [{"name": "s", "existing": "Total Sales"}]},
        {"type": "bar", "title": "bad", "fields": ["Product[Category]"], "measures": [{"name": "x", "dax": "SUMX(Nope, 1)"}]}]})
    fake(monkeypatch, two, target=None)
    monkeypatch.setattr(page.check, "rows", lambda v, src: ("ERROR", "Nope") if v["title"] == "bad" else ("OK", [{"[m1]": 1}]))
    r = page.build(str(tmp_path / "Shop.pbip"), "x", "m", share_names=False, write=True)
    written = [p for p in pbir.read_pages(pbir.report_dir(r["copy"])) if p["title"] == "New"][0]
    assert [v["type"] for v in written["visuals"]] == ["card"]


def test_show_sent_without_escalation(monkeypatch, capsys):
    fake(monkeypatch, GOOD)
    page.report(page.build(CSV, "x", "m", share_names=False, write=False), show_sent=True, preview=True)
    out = capsys.readouterr().out
    assert "nothing left this PC" in out and "OK" in out and "Shoes" in out
