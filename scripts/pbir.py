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


# ---- writing: a new page in a copy of the project ----------------------------------------------------------------
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
VISUAL = {"card": ("card", "Values", "Values"), "bar": ("clusteredBarChart", "Category", "Y"),
          "column": ("clusteredColumnChart", "Category", "Y"), "line": ("lineChart", "Category", "Y"),
          "pie": ("pieChart", "Category", "Y"), "table": ("tableEx", "Values", "Values")}
W, H, M, GAP, CARD_H = 1280, 720, 24, 16, 120


MARKER = ".fl-copy"  # in every copy fl makes: a user's own folder named fl-<Name> is never mistaken for one


def copy_project(pbip_path):
    """Copy <Name>.pbip/.Report/.SemanticModel into <dir>/fl-<Name>/ the first time; return the copy's .Report."""
    import shutil
    rdir = report_dir(pbip_path)
    name, src = rdir.name[:-len(".Report")], rdir.parent
    if (src / MARKER).exists():  # already the copy: keep adding pages to it
        return rdir
    dest = src / f"fl-{name}"
    if dest.exists() and not (dest / MARKER).exists():
        raise SystemExit(f"{dest} exists but was not made by fl: rename it, then run this again")
    if not dest.exists():
        tmp = src / f".fl-{name}.partial"  # copy, then rename: a crash never leaves a half copy that looks done
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        for part in (f"{name}.pbip", f"{name}.Report", f"{name}.SemanticModel"):
            (shutil.copytree if (src / part).is_dir() else shutil.copy2)(src / part, tmp / part)
        (tmp / MARKER).write_text("made by fabric-local: pages are added here, never to the original\n")
        tmp.rename(dest)
    return dest / f"{name}.Report"


def _load(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def _save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def _lit(text):
    return {"expr": {"Literal": {"Value": "'" + str(text).replace("'", "''") + "'"}}}


def _field(kind, entity, prop, extension=False):
    ref = {"Schema": "extension", "Entity": entity} if extension else {"Entity": entity}
    return {kind: {"Expression": {"SourceRef": ref}, "Property": prop}}


def _layout(types):
    """Cards in a top row, the rest in a 2-column grid below; positions in visual order."""
    cards = [i for i, t in enumerate(types) if t == "card"]
    rest = [i for i, t in enumerate(types) if t != "card"]
    pos = {}
    for k, i in enumerate(cards):
        w = (W - 2 * M - GAP * (len(cards) - 1)) / len(cards)
        pos[i] = (M + k * (w + GAP), M, w, CARD_H)
    top = M + (CARD_H + GAP if cards else 0)
    rows = -(-len(rest) // 2)
    for k, i in enumerate(rest):
        h = (H - M - top - GAP * (rows - 1)) / rows
        cols = 1 if len(rest) == 1 else 2
        w = (W - 2 * M - GAP * (cols - 1)) / cols
        pos[i] = (M + (k % cols) * (w + GAP), top + (k // cols) * (h + GAP), w, h)
    return [pos[i] for i in range(len(types))]


def _top_n(col, measure_field, n):
    """Power BI's Top N visual filter: keep the n values of col with the biggest measure."""
    import secrets
    t, c = col
    m = next(iter(measure_field.values()))
    src = {"Name": "m", "Entity": m["Expression"]["SourceRef"]["Entity"], "Type": 0}
    if m["Expression"]["SourceRef"].get("Schema"):
        src["Schema"] = m["Expression"]["SourceRef"]["Schema"]
    column = {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": c}}
    sub = {"Version": 2, "From": [{"Name": "c", "Entity": t, "Type": 0}, src],
           "Select": [{**column, "Name": "field"}],
           "OrderBy": [{"Direction": 2, "Expression": {"Measure": {"Expression": {"SourceRef": {"Source": "m"}},
                                                                    "Property": m["Property"]}}}],
           "Top": int(n)}
    return {"name": secrets.token_hex(10), "field": _field("Column", t, c), "type": "TopN",
            "filter": {"Version": 2,
                       "From": [{"Name": "subquery", "Expression": {"Subquery": {"Query": sub}}, "Type": 2},
                                {"Name": "c", "Entity": t, "Type": 0}],
                       "Where": [{"Condition": {"In": {"Expressions": [column],
                                                       "Table": {"SourceRef": {"Source": "subquery"}}}}}]}}


def _unique(base, clash):
    """base, else "base (fl)", "base (fl 2)", ... : the first name that does not clash."""
    name, n = base, 0
    while clash(name):
        n += 1
        name = f"{base} (fl)" if n == 1 else f"{base} (fl {n})"
    return name


def write_page(rdir, p):
    """Add plan p as a new page to the report at rdir (a copy); new measures become report measures. Returns the page name."""
    import secrets
    import pbi
    from plan import measure_dax, ref
    rdir = Path(rdir)
    model = pbi.schema(pbi.pbip_parts(str(rdir)))
    model_measures = {m["name"]: m["table"] for m in model["measures"]}
    taken = set(model_measures) | {c["name"] for t in model["tables"] for c in t["columns"]}
    ext_path = rdir / "definition" / "reportExtensions.json"
    ext = _load(ext_path) if ext_path.exists() else {"$schema": f"{SCHEMA}/reportExtension/1.0.0/schema.json",
                                                     "name": "extension", "entities": []}
    ext_measures = {m["name"]: (e["name"], m["expression"]) for e in ext["entities"] for m in e["measures"]}

    def bind(m, fields):
        """A projection field for plan measure m, adding a report measure when it is new."""
        if "existing" in m:
            return _field("Measure", model_measures[m["existing"]], m["existing"]), m["existing"]
        expr = measure_dax(m)
        table = ref(m["column"])[0] if "column" in m else (ref(fields[0])[0] if fields else model["tables"][0]["table"])
        name = _unique(m.get("name") or "Measure",
                       lambda x: x in taken or (x in ext_measures and ext_measures[x] != (table, expr)))
        if name not in ext_measures:
            ext_measures[name] = (table, expr)
            dtype = "Integer" if m.get("agg") in ("count", "distinctcount") else "Double"  # PBIR names, not TMDL's int64
            ent = next((e for e in ext["entities"] if e["name"] == table), None)
            if ent is None:
                ent = {"name": table, "measures": []}
                ext["entities"].append(ent)
            ent["measures"].append({"name": name, "dataType": dtype, "expression": expr})
        return _field("Measure", table, name, extension=True), name

    pages = rdir / "definition" / "pages"
    meta = _load(pages / "pages.json")
    titles = {pg["title"] for pg in read_pages(rdir)}
    title = _unique(p.get("page") or "New page", titles.__contains__)
    page = secrets.token_hex(10)
    _save(pages / page / "page.json", {"$schema": f"{SCHEMA}/page/2.1.0/schema.json", "name": page,
                                       "displayName": title, "displayOption": "FitToPage", "height": H, "width": W})
    for i, (v, (x, y, w, h)) in enumerate(zip(p["visuals"], _layout([v["type"] for v in p["visuals"]]))):
        vtype, field_role, measure_role = VISUAL[v["type"]]
        state, sort = {}, None
        for f in v["fields"]:
            t, c = ref(f)
            proj = {"field": _field("Column", t, c), "queryRef": f"{t}.{c}", "nativeQueryRef": c}
            state.setdefault(field_role, {"projections": []})["projections"].append(proj)
            if v["type"] == "line" and sort is None:
                sort = {"field": proj["field"], "direction": "Ascending"}
        first = None
        for m in v["measures"]:
            fld, name = bind(m, v["fields"])
            first = first or fld
            proj = {"field": fld, "queryRef": f"{next(iter(fld.values()))['Expression']['SourceRef']['Entity']}.{name}",
                    "nativeQueryRef": name}
            state.setdefault(measure_role, {"projections": []})["projections"].append(proj)
            if v["type"] in ("bar", "column", "pie", "table") and sort is None:
                sort = {"field": fld, "direction": "Descending"}
        query = {"queryState": state, **({"sortDefinition": {"sort": [sort]}} if sort else {})}
        vname = secrets.token_hex(10)
        top = v.get("top_n") if v["type"] in ("bar", "column", "pie", "table") and v["fields"] else None
        _save(pages / page / "visuals" / vname / "visual.json", {
            "$schema": f"{SCHEMA}/visualContainer/2.14.0/schema.json", "name": vname,
            **({"filterConfig": {"filters": [_top_n(ref(v["fields"][0]), first, top)]}} if top else {}),
            "position": {"x": round(x), "y": round(y), "z": i, "height": round(h), "width": round(w), "tabOrder": i},
            "visual": {"visualType": vtype, "query": query,
                       "visualContainerObjects": {"title": [{"properties": {"show": {"expr": {"Literal": {"Value": "true"}}},
                                                                             "text": _lit(v.get("title", ""))}}]}}})
    if ext["entities"]:
        _save(ext_path, ext)
    meta["pageOrder"] = meta.get("pageOrder", []) + [page]
    meta["activePageName"] = page
    _save(pages / "pages.json", meta)
    return page
