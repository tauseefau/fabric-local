"""Read (and, later, write) Power BI report pages in PBIR format: <Name>.Report/definition/pages/<page>/visuals/<v>/visual.json."""
import json
from pathlib import Path


def report_dir(path):
    """The .Report folder of a project, from its .pbip, .Report or .SemanticModel path."""
    p = Path(path.rstrip("/\\"))
    return p if p.name.endswith(".Report") else p.parent / (p.name.rsplit(".", 1)[0] + ".Report")


def _fields(visual):
    """Every field a visual uses, as Table[Name], in query order."""
    out = []
    for role in visual.get("query", {}).get("queryState", {}).values():
        for proj in role.get("projections", []):
            kind, = proj["field"].values()  # {"Column": {...}} or {"Measure": {...}}
            out.append(f"{kind['Expression']['SourceRef']['Entity']}[{kind['Property']}]")
    return out


def read_pages(rdir):
    """[{name, title, visuals: [{type, fields}]}] in the report's page order."""
    pages = Path(rdir) / "definition" / "pages"
    out = []
    for name in json.loads((pages / "pages.json").read_text(encoding="utf-8-sig"))["pageOrder"]:
        page = json.loads((pages / name / "page.json").read_text(encoding="utf-8-sig"))
        visuals = []
        for f in sorted((pages / name / "visuals").glob("*/visual.json")):
            v = json.loads(f.read_text(encoding="utf-8-sig")).get("visual")
            if v:  # groups and shapes have no "visual"
                visuals.append({"type": v["visualType"], "fields": _fields(v)})
        out.append({"name": name, "title": page.get("displayName", name), "visuals": visuals})
    return out
