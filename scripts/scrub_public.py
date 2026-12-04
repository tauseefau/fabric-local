"""Write a shareable copy of data/*.jsonl to data/public/ with tenant details removed.

Each GUID from our demo tenant becomes a stable fake GUID (the same input always gets
the same fake, so tool calls still match the IDs in tool output). GUIDs that also
appear in the public skill docs (app IDs, API constants) are kept.
Usage: python scripts/scrub_public.py
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "data", ROOT / "data" / "public"
DOCS = Path.home() / ".claude/plugins/cache/fabric-collection"
FILES = ["train_v4.jsonl", "train_v3.jsonl", "train.jsonl", "eval.jsonl", "agent_tasks.jsonl",
         "agent_transcripts.jsonl", "skill_requests.json",
         "dax_requests.jsonl", "dax_answers.jsonl", "train_dax.jsonl"]
GUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
# Your own names and hosts, one "pattern => replacement" per line (regex, case-insensitive).
# Kept out of git (see .gitignore): the file itself would leak what it removes.
WORDS_FILE = ROOT / "scrub_words.txt"
WORDS = [tuple(x.strip() for x in line.split("=>", 1))
         for line in (WORDS_FILE.read_text().splitlines() if WORDS_FILE.exists() else [])
         if "=>" in line and not line.lstrip().startswith("#")]


def public_guids():
    found = set()
    for p in DOCS.rglob("*"):
        if p.is_file() and p.suffix in {".md", ".json", ".yml", ".yaml", ".py", ".ps1", ".sh"}:
            found |= {g.lower() for g in GUID.findall(p.read_text(errors="ignore"))}
    return found


def scrub(text, keep, mapping):
    def fake(m):
        g = m.group(0).lower()
        if g in keep:
            return m.group(0)
        n = mapping.setdefault(g, len(mapping) + 1)
        return f"00000000-0000-4000-8000-{n:012x}"
    text = GUID.sub(fake, text)
    for pat, rep in WORDS:
        text = re.sub(pat, rep, text, flags=re.I)
    return text


def main():
    keep, mapping = public_guids(), {}
    OUT.mkdir(exist_ok=True)
    for name in FILES:
        (OUT / name).write_text(scrub((DATA / name).read_text(), keep, mapping))
    print(f"kept {len(keep)} public-doc GUIDs, replaced {len(mapping)} tenant GUIDs -> {OUT}")


if __name__ == "__main__":
    assert scrub("x 3BFC79CC-8791-409c-8271-d397e9ec2c21 y 3bfc79cc-8791-409c-8271-d397e9ec2c21", set(), {}) \
        == "x 00000000-0000-4000-8000-000000000001 y 00000000-0000-4000-8000-000000000001"
    if not WORDS:
        print(f"warning: no {WORDS_FILE.name}; only GUIDs are replaced")
    main()
