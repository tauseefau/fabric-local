"""Read (and, later, write) Power BI report pages in PBIR format: <Name>.Report/definition/pages/<page>/visuals/<v>/visual.json."""
import json
from pathlib import Path


def report_dir(path):
    """The .Report folder of a project, from its .pbip, .Report or .SemanticModel path."""
    p = Path(path.rstrip("/\\"))
    return p if p.name.endswith(".Report") else p.parent / (p.name.rsplit(".", 1)[0] + ".Report")


def _name(field):
    """Table[Name] of a projection field: Column/Measure directly, or inside Aggregation/HierarchyLevel wrappers."""
    for _ in range(5):
        if not isinstance(field, dict) or len(field) != 1:
            return None
        node, = field.values()
        if not isinstance(node, dict):
            return None
        entity = node.get("Expression", {}).get("SourceRef", {}).get("Entity")
        if entity and "Property" in node:
            return f"{entity}[{node['Property']}]"
        field = node.get("Expression")
    return None


def _fields(visual):
    """Every field a visual uses, as Table[Name], in query order; fields it can't name are skipped."""
    names = (_name(proj.get("field")) for role in visual.get("query", {}).get("queryState", {}).values()
             for proj in role.get("projections", []))
    return [n for n in names if n]


def read_pages(rdir):
    """[{name, title, visuals: [{type, fields}]}] in the report's page order."""
    pages = Path(rdir) / "definition" / "pages"
    out = []
    order = json.loads((pages / "pages.json").read_text(encoding="utf-8-sig")).get("pageOrder")
    for name in order or sorted(d.name for d in pages.iterdir() if (d / "page.json").is_file()):
        page = json.loads((pages / name / "page.json").read_text(encoding="utf-8-sig"))
        visuals = []
        for f in sorted((pages / name / "visuals").glob("*/visual.json")):
            v = json.loads(f.read_text(encoding="utf-8-sig")).get("visual")
            if v:  # groups and shapes have no "visual"
                visuals.append({"type": v.get("visualType", "unknown"), "fields": _fields(v)})
        out.append({"name": name, "title": page.get("displayName", name), "visuals": visuals})
    return out
