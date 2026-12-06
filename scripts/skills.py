"""Read the installed Fabric / Power BI skills and build the prompts the model sees.

Training (build_dataset.py) and inference (ask.py) both use these functions, so
the model is taught to *read* whatever skill text it is given rather than to
memorise today's skills. When the plugins update, ask.py simply reads the new
SKILL.md files; no retraining is needed unless the prompt format changes.
"""
import os
import re
from pathlib import Path

_CLAUDE_CACHE = Path.home() / ".claude/plugins/cache/fabric-collection"
PLUGIN_CACHE = Path(os.environ.get(  # else Claude Code's plugin cache, else install.sh's clone
    "FABRIC_SKILLS_CACHE",
    _CLAUDE_CACHE if _CLAUDE_CACHE.is_dir() else Path.home() / "skills-for-fabric/plugins"))

ROUTER_SYSTEM = """You route Microsoft Fabric and Power BI requests to a skill.
Read the candidate skill descriptions. Reply with exactly one skill name from the list, or `none` if no candidate fits. No other text.

CANDIDATES
{candidates}"""

DOC_SYSTEM = """You are a Microsoft Fabric and Power BI assistant. Answer using ONLY the skill documentation excerpt below.
Reply with the single command or code block from the excerpt that does what the user asks. If the excerpt does not cover it, reply `not in excerpt`.

SKILL: {skill}
EXCERPT
{excerpt}"""


def _version_key(path):
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-]", path.name)]


def skill_files():
    """SKILL.md of the newest installed version of each plugin; first plugin wins on duplicate names."""
    files = {}
    for plugin in sorted(PLUGIN_CACHE.glob("*")):
        if (plugin / "skills").is_dir():  # a git clone of microsoft/skills-for-fabric: <clone>/plugins/<plugin>/skills
            versions = [plugin]
        else:  # Claude Code plugin cache: <cache>/<plugin>/<version>/skills
            versions = sorted((p for p in plugin.glob("*") if p.is_dir()), key=_version_key)
        if not versions:
            continue
        for f in sorted(versions[-1].glob("skills/*/SKILL.md")):
            files.setdefault(f.parent.name, f)
    return files


def frontmatter(text):
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    meta = {}
    if m:
        for line in m[1].splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip('"')
    return meta, text[m.end():] if m else text


def load_skills():
    out = []
    for name, f in skill_files().items():
        meta, _ = frontmatter(f.read_text())
        out.append({"name": meta.get("name", name), "description": meta.get("description", ""), "path": f})
    return out


def short(desc, words=40):
    w = desc.split()
    return " ".join(w[:words]) + (" ..." if len(w) > words else "")


def router_prompt(candidates):
    return ROUTER_SYSTEM.format(candidates="\n".join(
        f"- {c['name']}: {short(c['description'])}" for c in candidates))


def doc_prompt(skill, excerpt):
    return DOC_SYSTEM.format(skill=skill, excerpt=excerpt)


def sections(skill, max_words=170):
    """(heading, text) chunks from SKILL.md and references/*.md, each at most max_words."""
    return [(h, t) for _, h, t in doc_sections(skill, max_words)]


def doc_sections(skill, max_words=170):
    """(path, heading, text) chunks from SKILL.md and references/*.md, each at most max_words."""
    root = skill["path"].parent
    docs = [skill["path"]] + sorted(root.glob("references/**/*.md"))
    out = []
    for doc in docs:
        _, body = frontmatter(doc.read_text())
        chunks, fenced = [], False
        for line in body.splitlines():
            if line.lstrip().startswith("```"):
                fenced = not fenced
            if not fenced and re.match(r"#{1,4} \S", line):  # '# x' inside code is a comment, not a heading
                chunks.append([line])
            elif chunks:
                chunks[-1].append(line)
        for lines in chunks:
            text = "\n".join(lines).strip()
            if len(text.split()) <= max_words:
                out.append((doc, lines[0].lstrip("#").strip(), text))
    return out


def code_blocks(text):
    return [(lang or "text", code.strip()) for lang, code in
            re.findall(r"```(\w*)\n(.*?)```", text, re.S)]
