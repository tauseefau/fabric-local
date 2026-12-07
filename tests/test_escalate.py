import json

import escalate


def test_unset_means_nothing_leaves(monkeypatch):
    monkeypatch.delenv("FL_ESCALATE", raising=False)
    assert escalate.target() is None
    assert escalate.ask("hello") is None


def test_runs_the_command_with_prompt_on_stdin(monkeypatch):
    monkeypatch.setenv("FL_ESCALATE", "tr a-z A-Z")
    assert escalate.ask("hello it's me") == "HELLO IT'S ME"


def test_failing_command_returns_none(monkeypatch):
    monkeypatch.setenv("FL_ESCALATE", "exit 3")
    assert escalate.ask("x") is None


def test_runs_in_an_empty_folder(monkeypatch):
    monkeypatch.setenv("FL_ESCALATE", "ls -A | wc -l")
    assert escalate.ask("x").strip() == "0"


def test_is_local():
    assert escalate.is_local("ollama run qwen3:32b")
    assert not escalate.is_local("claude -p --tools ''")
    assert not escalate.is_local("myollama run x")


def test_log_appends_jsonl(monkeypatch, tmp_path):
    monkeypatch.setenv("FL_LOG_DIR", str(tmp_path))
    escalate.log({"sent": "a"})
    escalate.log({"sent": "b"})
    lines = (tmp_path / "escalations.jsonl").read_text().splitlines()
    assert [json.loads(x)["sent"] for x in lines] == ["a", "b"]
    assert "time" in json.loads(lines[0])
