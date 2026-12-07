#!/usr/bin/env python3
"""Read a semantic model's schema and run DAX against it, with Azure CLI tokens.

    python3 scripts/pbi.py schema retail-demo-dev sm_retail          # tables, columns, measures as JSON
    python3 scripts/pbi.py query  retail-demo-dev sm_retail 'EVALUATE ROW("x", 1)'

`fab get ... -q definition` fails here ("Failed to decode JWT token") and `fab api` does not wait for the
long-running getDefinition, so this calls the REST APIs directly. Read-only: getDefinition and executeQueries.
"""
import base64
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

FABRIC = "https://api.fabric.microsoft.com"
PBI = "https://analysis.windows.net/powerbi/api"
AUTO_DATE = ("LocalDateTable_", "DateTableTemplate_")  # Desktop's hidden auto date tables
_tokens = {}


def token(resource):
    if resource not in _tokens:
        _tokens[resource] = subprocess.run(
            ["az", "account", "get-access-token", "--resource", resource, "--query", "accessToken", "-o", "tsv"],
            capture_output=True, text=True, check=True).stdout.strip()
    return _tokens[resource]


def call(method, url, resource, body=None, tries=4):
    for attempt in range(tries):  # network blips (connection refused/reset) are retried; HTTP errors are returned
        try:
            return _call(method, url, resource, body)
        except urllib.error.URLError as e:
            if isinstance(e, urllib.error.HTTPError) or attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def _call(method, url, resource, body):
    req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": "Bearer " + token(resource), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
            return r.status, dict(r.headers), json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, dict(e.headers), json.loads(raw)
        except ValueError:
            return e.code, dict(e.headers), {"raw": raw.decode(errors="replace")[:500]}


def ids(workspace, model):
    _, _, ws = call("GET", f"{FABRIC}/v1/workspaces", FABRIC)
    ws_id = next((w["id"] for w in ws["value"] if w["displayName"] == workspace), None)
    if not ws_id:
        sys.exit(f"workspace not found: {workspace!r} (az login as a user who can see it?)")
    _, _, items = call("GET", f"{FABRIC}/v1/workspaces/{ws_id}/semanticModels", FABRIC)
    sm_id = next((i["id"] for i in items["value"] if i["displayName"] == model), None)
    if not sm_id:
        sys.exit(f"semantic model {model!r} not in {workspace!r}; it has: {', '.join(i['displayName'] for i in items['value'])}")
    return ws_id, sm_id


def definition(ws_id, sm_id):
    """TMDL parts as {path: text}. getDefinition is long-running: 202 + Location, poll it, then GET .../result."""
    status, headers, body = call("POST", f"{FABRIC}/v1/workspaces/{ws_id}/semanticModels/{sm_id}/getDefinition?format=TMDL", FABRIC)
    if status == 202:
        op = headers["Location"]
        for _ in range(60):
            time.sleep(int(headers.get("Retry-After", 2)))
            status, headers, body = call("GET", op, FABRIC)
            if (body or {}).get("status") in ("Succeeded", "Failed"):
                break
        if (body or {}).get("status") != "Succeeded":
            raise RuntimeError(f"getDefinition operation: {json.dumps(body)[:300]}")
        status, headers, body = call("GET", op.rstrip("/") + "/result", FABRIC)
    if status != 200 or "definition" not in (body or {}):
        raise RuntimeError(f"getDefinition failed: {status} {json.dumps(body)[:300]}")
    return {p["path"]: base64.b64decode(p["payload"]).decode() for p in body["definition"]["parts"]}


def schema(parts):
    """Tables with columns (name, dataType) and measures (name, expression) parsed from TMDL."""
    out = {"tables": [], "measures": []}
    for path, text in sorted(parts.items()):
        if not re.match(r"definition/tables/.+\.tmdl$", path):
            continue
        name = re.search(r"^table\s+'?([^'\n]+?)'?\s*$", text, re.M).group(1)
        cols = re.findall(r"^\tcolumn\s+'?([^'\n=]+?)'?\s*(?:=.*)?\n(?:\t\t.*\n)*?\t\tdataType:\s*(\w+)", text, re.M)
        out["tables"].append({"table": name, "columns": [{"name": c, "type": t} for c, t in cols]})
        for m in re.finditer(r"^\tmeasure\s+'?([^'\n=]+?)'?\s*=\s*(.*?)(?=\n\t\t\w+:|\n\t[a-z]|\n\n|\Z)", text, re.M | re.S):
            rest = text[m.end():]
            block = rest[:re.search(r"\n\t[a-z]|\Z", rest).start()]  # this measure's properties, up to the next object
            fmt = re.search(r"^\t\tformatString:\s*(.+?)\s*$", block, re.M)
            out["measures"].append({"table": name, "name": m[1], "expression": " ".join(m[2].split()),
                                    "format": fmt[1] if fmt else None})
    return out


def pbip_parts(path):
    """TMDL table files of a local Power BI project, as {path: text} for schema().
    Takes the .pbip file, the .SemanticModel folder or the .Report folder next to it. Skips auto date tables."""
    from pathlib import Path
    p = Path(path.rstrip("/\\"))
    sm = p if p.name.endswith(".SemanticModel") else p.parent / (p.name.rsplit(".", 1)[0] + ".SemanticModel")
    tables = sm / "definition" / "tables"
    if not tables.is_dir():
        sys.exit(f"no TMDL tables in {tables} (save the report as a Power BI project, .pbip, with TMDL)")
    read = lambda f: f.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    parts = {f"definition/tables/{f.name}": read(f)
             for f in sorted(tables.glob("*.tmdl")) if not f.name.startswith(AUTO_DATE)}
    rels = sm / "definition" / "relationships.tmdl"
    if rels.is_file():
        parts["definition/relationships.tmdl"] = read(rels)
    return parts


def _unquote(name):
    return name[1:-1].replace("''", "'") if name.startswith("'") else name


def _column_ref(ref):
    """'P  L March 2021'.Sku -> ("P  L March 2021", "Sku")"""
    m = re.match(r"('(?:[^']|'')+'|[^.]+)\.(.+)$", ref.strip())
    return _unquote(m[1]), _unquote(m[2])


def relationships(parts):
    """Relationships from definition/relationships.tmdl, without those to auto date tables."""
    out = []
    for block in re.split(r"^relationship\s", parts.get("definition/relationships.tmdl", ""), flags=re.M)[1:]:
        f, t = (re.search(rf"^\t{k}Column:\s*(.+)$", block, re.M) for k in ("from", "to"))
        if not (f and t):
            continue
        (ft, fc), (tt, tc) = _column_ref(f[1]), _column_ref(t[1])
        if not ft.startswith(AUTO_DATE) and not tt.startswith(AUTO_DATE):
            out.append({"from_table": ft, "from_column": fc, "to_table": tt, "to_column": tc,
                        "active": not re.search(r"^\tisActive:\s*false", block, re.M)})
    return out


def query(ws_id, sm_id, dax):
    """(ok, rows) or (False, error text) from executeQueries."""
    status, _, body = call("POST", f"https://api.powerbi.com/v1.0/myorg/groups/{ws_id}/datasets/{sm_id}/executeQueries", PBI,
                           {"queries": [{"query": dax}], "serializerSettings": {"includeNulls": True}})
    if status != 200:
        return False, json.dumps((body or {}).get("error", body))[:400]
    res = body["results"][0]
    if "error" in res:
        return False, json.dumps(res["error"])[:400]
    return True, res["tables"][0]["rows"]


if __name__ == "__main__":
    assert schema({"definition/tables/fact_sales.tmdl": "table fact_sales\n\tmeasure 'Total Sales' = SUM(fact_sales[line_total])\n\t\tformatString: 0\n\n\tcolumn line_total\n\t\tdataType: decimal\n\t\tsummarizeBy: sum\n"}) == \
        {"tables": [{"table": "fact_sales", "columns": [{"name": "line_total", "type": "decimal"}]}],
         "measures": [{"table": "fact_sales", "name": "Total Sales", "expression": "SUM(fact_sales[line_total])", "format": "0"}]}
    if sys.argv[1] == "pbip":  # pbi.py pbip <project path>: schema of a local project
        print(json.dumps(schema(pbip_parts(sys.argv[2])), indent=1))
        sys.exit()
    cmd, ws, sm = sys.argv[1:4]
    w, s = ids(ws, sm)
    if cmd == "schema":
        print(json.dumps(schema(definition(w, s)), indent=1))
    else:
        print(query(w, s, sys.argv[4]))
