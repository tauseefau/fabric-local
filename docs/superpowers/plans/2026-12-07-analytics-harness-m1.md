# Analytics harness M1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. The user asked for development with the ECC toolkit: run each task with `ecc:tdd-workflow`, and review Python with `ecc:python-review` before each commit.

**Goal:** `fl page <.pbip> "request"` adds a checked report page to a copy of a Power BI project; `fl preview <.pbip | workspace/model | xlsx | csv> "request"` plans and checks the same kind of page and prints the numbers without writing anything.

**Architecture:** Flat modules in `scripts/` next to the working ones (`pbi.py`, `ask.py`, `dax_teach.py`). New: `pbir.py` (read/write report pages), `plan.py` (report plan: prompt, parse, validate, to-DAX), `mask.py`, `escalate.py`, `check.py` (run each visual's query), `sheets.py` (Excel/CSV via DuckDB), `page.py` (CLI orchestrator). `fl` gets two subcommands.

**Tech Stack:** Python 3.10+, stdlib + `duckdb` (only for Excel/CSV), Ollama, pytest (dev only, in `.venv`).

**Spec:** `docs/superpowers/specs/2026-12-07-analytics-harness-design.md`. Supersedes the unbuilt `2026-12-05-powerbi-local-skill.md` plan.

## Global Constraints

- Data values never go to a cloud model; names go masked unless `--share-names`. Masking is code, never the model.
- Every visual is labelled `OK`, `ERROR: <detail>` or `NOT CHECKED` in the output; nothing is silently unchecked.
- Never write into the analyst's original project: pages go into a copy at `<dir>/fl-<Name>/` (same file names inside).
- `FL_ESCALATE` unset means no escalation and nothing leaves the machine. Escalate once per failed check, never on `OK`.
- `fl ask|dax|schema` keep working unchanged.
- Tests and fixtures contain no tenant data, no real workspace/tenant IDs, nothing from the user's OneDrive.
- Escalation log: `~/.fabric-local/log/escalations.jsonl`, local only.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Names with spaces, quotes and brackets (`'P  L March 2021'`, `Recorded Sales (INR)`): DAX quoting must be right everywhere (tests in Tasks 3 and 6).
2. Model reply with prose around the JSON, or invalid JSON: `parse` returns `None` and no page is written (Tasks 3, 9).
3. A plan field that doesn't exist in the schema: the visual is rejected before any query runs (Task 3).
4. Masked text where one name is a prefix of another (`Sales` / `Sales Amount`): unmask must not corrupt (Task 4).
5. Running `fl page` twice: the second run reuses the copy and adds another page, never touching the original (Task 7).

---

### Task 1: Test setup, and relationships in the schema

**Files:**
- Create: `tests/conftest.py`, `tests/test_pbi.py`, fixture project `tests/fixtures/Shop.pbip`, `tests/fixtures/Shop.SemanticModel/definition/{tables/Sales.tmdl,tables/Product.tmdl,relationships.tmdl}`, `tests/fixtures/Shop.Report/definition/{version.json,report.json,pages/pages.json,pages/p1/page.json,pages/p1/visuals/v1/visual.json}`
- Modify: `scripts/pbi.py` (`pbip_parts`, new `relationships`)

**Interfaces:**
- Produces: `pbi.relationships(parts: dict) -> list[dict]` with keys `from_table, from_column, to_table, to_column`; `pbip_parts` also returns `definition/relationships.tmdl` when present; each `pbi.schema()` measure also gets `format` (from `formatString:`, else `None`). The existing keys are unchanged.
- Fixture: table `Sales` (`Order Date: dateTime`, `Channel: string`, `Amount: decimal`, `ProductKey: int64`; measure `Total Sales = SUM(Sales[Amount])`, `formatString: #,0`), table `Product` (`ProductKey: int64`, `Category: string`), one relationship Sales.ProductKey → Product.ProductKey, one page "Overview" with one card bound to `[Total Sales]`. `.tmdl` files use CRLF line endings, as Desktop writes them. PBIR JSON copies the shapes of a Desktop-saved report (version 2.0.0).

- [ ] **Step 1:** `.venv/bin/pip install pytest duckdb`; `tests/conftest.py` puts `scripts/` on `sys.path` and defines `FIX`.
- [ ] **Step 2: Write the failing tests**

```python
def test_relationships_from_fixture():
    parts = pbi.pbip_parts(str(FIX / "Shop.Report"))
    assert pbi.relationships(parts) == [{"from_table": "Sales", "from_column": "ProductKey",
                                          "to_table": "Product", "to_column": "ProductKey"}]

def test_relationships_quoted_names_and_auto_date_skipped():
    tmdl = ("relationship a\n\tfromColumn: 'P  L March 2021'.Sku\n\ttoColumn: May-2022.Sku\n\n"
            "relationship b\n\tfromColumn: Sales.Date\n\ttoColumn: LocalDateTable_05ea.Date\n")
    assert pbi.relationships({"definition/relationships.tmdl": tmdl}) == [
        {"from_table": "P  L March 2021", "from_column": "Sku", "to_table": "May-2022", "to_column": "Sku"}]

def test_schema_of_fixture_unchanged():
    sch = pbi.schema(pbi.pbip_parts(str(FIX / "Shop.pbip")))
    assert [t["table"] for t in sch["tables"]] == ["Product", "Sales"]
    assert sch["measures"][0]["name"] == "Total Sales"
```

- [ ] **Step 3:** `.venv/bin/pytest tests/test_pbi.py -v` → FAIL (`relationships` not defined).
- [ ] **Step 4:** Implement. Relationships that touch `LocalDateTable_`/`DateTableTemplate_` tables are dropped.
- [ ] **Step 5:** Tests pass; `python3 scripts/pbi.py pbip tests/fixtures/Shop.pbip` still prints the schema.
- [ ] **Step 6:** Commit `feat(pbi): read relationships; test fixtures`.

### Task 2: Read existing report pages

**Files:** Create `scripts/pbir.py`, `tests/test_pbir.py`

**Interfaces:**
- Produces: `pbir.report_dir(path: str) -> Path` (the `.Report` folder from a `.pbip`, `.Report` or `.SemanticModel` path); `pbir.read_pages(report_dir: Path) -> list[dict]` → `[{"name", "title", "visuals": [{"type", "fields": ["Table[Name]"]}]}]` in `pages.json` order; `type` is the PBIR `visualType`; fields come from every `query.queryState.*.projections[].field` (Column or Measure → `Entity[Property]`).

- [ ] **Step 1: Failing test**

```python
def test_read_pages_fixture():
    pages = pbir.read_pages(pbir.report_dir(str(FIX / "Shop.pbip")))
    assert pages == [{"name": "p1", "title": "Overview",
                      "visuals": [{"type": "card", "fields": ["Sales[Total Sales]"]}]}]
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5:** Manual check: `read_pages` on the user's real project lists 3 pages ("Sales Trend", "Sales Command Center", one more). Print only titles and types; don't commit any output.
- [ ] **Step 6:** Commit `feat(pbir): read existing report pages`.

### Task 3: The report plan

**Files:** Create `scripts/plan.py`, `tests/test_plan.py`

**Interfaces:**
- Consumes: `pbi.schema()` dict, `pbi.relationships()`, `pbir.read_pages()`.
- Produces:
  - Plan shape: `{"page": str, "visuals": [{"type": "card|bar|column|line|table|pie", "title": str, "fields": ["Table[Column]"], "measures": [M], "top_n": int|null}]}`, where `M` is one of
    `{"name", "existing": "<measure name>"}` · `{"name", "agg": "sum|count|distinctcount|average|min|max", "column": "Table[Column]", "filter": {"column": "Table[Column]", "value": str}|null}` · `{"name", "dax": str}`.
  - `plan.system_prompt(sch: dict, rels: list, pages: list) -> str`: lists tables and columns with types, measures, relationships, and existing page titles with their visual types; asks for JSON only, in the shape above; tells the model to reuse existing measures and not repeat an existing page.
  - `plan.parse(answer: str) -> dict | None`: the first JSON object in the text, or `None`.
  - `plan.validate(p: dict, sch: dict, native_ok: bool) -> list[str]`: the errors (empty means valid). It flags an unknown type, table, column or measure; an unknown agg; a `dax` measure when `not native_ok`; a card with fields; a non-card visual with no fields; and a visual with no measures.
  - `plan.ref(s: str) -> tuple[str, str]`: parses `Table[Column]`; the table name may contain spaces.
  - `plan.measure_dax(m: dict) -> str`:
    - `existing` → `[Name]`;
    - agg → `SUM('T'[c])` and so on; `count` → `COUNT`;
    - with a filter → `CALCULATE(<agg>, 'T'[c] = "v")`, with `'` doubled in table names and `"` doubled in values;
    - `dax` → unchanged.

- [ ] **Step 1: Failing tests**

```python
def test_parse_json_inside_prose():
    assert plan.parse('Here:\n```json\n{"page": "x", "visuals": []}\n```')["page"] == "x"
    assert plan.parse("no json here") is None

def test_validate_flags_unknown_field_and_native():
    p = {"page": "x", "visuals": [{"type": "bar", "title": "t", "fields": ["Sales[Nope]"],
         "measures": [{"name": "m", "dax": "1"}], "top_n": 5}]}
    errs = plan.validate(p, SCH, native_ok=False)
    assert any("Sales[Nope]" in e for e in errs) and any("dax" in e for e in errs)

def test_measure_dax_quoting():
    m = {"name": "m", "agg": "sum", "column": "P  L March 2021[Amount]",
         "filter": {"column": "P  L March 2021[Channel]", "value": 'Say "hi"'}}
    assert plan.measure_dax(m) == \
        "CALCULATE(SUM('P  L March 2021'[Amount]), 'P  L March 2021'[Channel] = \"Say \"\"hi\"\"\")"
    assert plan.measure_dax({"name": "x", "existing": "Recorded Sales (INR)"}) == "[Recorded Sales (INR)]"
```

- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement. **Step 4:** PASS. **Step 5:** Commit `feat(plan): report plan prompt, parse, validate, to DAX`.

### Task 4: Masking

**Files:** Create `scripts/mask.py`, `tests/test_mask.py`

**Interfaces:**
- Produces: `mask.Masker(sch: dict)` with `.mapping() -> list[tuple[str, str, str]]` (real name, token, role: the table the "what was sent" view prints), and:
  - `.text(s: str) -> str`: real names → tokens (tables `T<n>`, columns `C<n>`, measures `M<n>`, numbered in schema order);
  - `.unmask(s: str) -> str`;
  - `.schema_text() -> str`: masked tables and columns with a role per column (`date` for dateTime, `number` for int64/decimal/double, `category` for string), and measures listed as `M<n>: measure` without formulas.

- [ ] **Step 1: Failing tests**

```python
def test_roundtrip_prefix_names():
    sch = {"tables": [{"table": "Sales", "columns": [{"name": "Sales Amount", "type": "decimal"}]}],
           "measures": [{"table": "Sales", "name": "Sales", "expression": "1"}]}
    m = mask.Masker(sch)
    s = "SUM('Sales'[Sales Amount]) / [Sales]"
    assert "Sales" not in m.text(s)
    assert m.unmask(m.text(s)) == s

def test_schema_text_has_roles_not_names():
    t = mask.Masker(SCH).schema_text()
    assert "date" in t and "Order Date" not in t
```

- [ ] **Step 2–4:** FAIL → implement (replace the longest names first; unmask tokens on word boundaries) → PASS. **Step 5:** Commit `feat(mask): mask schema names for escalation`.

### Task 5: Escalation

**Files:** Create `scripts/escalate.py`, `tests/test_escalate.py`

**Interfaces:**
- Produces:
  - `escalate.target() -> str | None`: `FL_ESCALATE`, or `None`.
  - `escalate.is_local(cmd: str) -> bool`: true when the command starts with `ollama `.
  - `escalate.ask(prompt: str) -> str | None`: runs `FL_ESCALATE` with `shell=True`, the prompt on stdin, the working directory a fresh temp dir and a 300 s timeout. Returns `None` if the variable is unset or the exit code isn't 0.
  - `escalate.log(record: dict) -> None`: appends one JSON line to `~/.fabric-local/log/escalations.jsonl`. Tests override the folder with `FL_LOG_DIR`.

- [ ] **Step 1: Failing tests:**
  - `ask` returns `None` when `FL_ESCALATE` is unset;
  - with `FL_ESCALATE='tr a-z A-Z'`, it returns the prompt in upper case;
  - `is_local('ollama run x')` is true and `is_local('claude -p')` is false;
  - `log` writes one line under `tmp_path`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** Commit `feat(escalate): FL_ESCALATE command and local log`.

### Task 6: Check each visual

**Files:** Create `scripts/check.py`, `tests/test_check.py`

**Interfaces:**
- Consumes: `plan.measure_dax`, `plan.ref`, `pbi.query`.
- Produces:
  - `check.visual_query(v: dict) -> str`:
    - card → `EVALUATE ROW("m1", <dax>, ...)`;
    - other types → `EVALUATE TOPN(<top_n or 1000>, SUMMARIZECOLUMNS('T'[c], ..., "m1", <dax>, ...), [m1], DESC)`.
  - `check.run(v: dict, source: dict) -> tuple[str, str]`:
    - returns `("OK", "<n> rows")`, `("ERROR", detail)` or `("NOT CHECKED", reason)`;
    - `source` is `{"kind": "fabric", "ws": id, "sm": id}` or `{"kind": "pbip", "path": str}`;
    - a query that returns no rows, or only blanks, counts as `ERROR`.

- [ ] **Step 1: Failing tests:**
  - the exact `visual_query` strings for a card, and for a bar with `top_n: 5` over `'P  L March 2021'[Category]`;
  - `run` on a `pbip` source returns `("NOT CHECKED", ...)`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Live check (needs `az login`): `run` on a card with `existing` = an existing `sm_retail` measure, on `retail-demo-dev/sm_retail`, returns `OK`. This is not a committed test.
- [ ] **Step 6:** Commit `feat(check): run each visual's query`.

### Task 7: Write the page into a copy of the project

**Files:** Modify `scripts/pbir.py`; Create `tests/test_pbir_write.py`

**Interfaces:**
- Produces:
  - `pbir.copy_project(pbip_path: str) -> Path`: copies `<Name>.pbip`, `<Name>.Report` and `<Name>.SemanticModel` into `<dir>/fl-<Name>/` once, reuses that copy on later calls, and returns the copy's `.Report` folder.
  - `pbir.write_page(report_dir: Path, p: dict) -> str`: creates a new page folder with a random 20-hex name, appends it to `pageOrder`, and returns the page name.
- Visual mapping:
  - card → `card` (role `Values`);
  - bar → `clusteredBarChart`, column → `clusteredColumnChart`, line → `lineChart`, pie → `pieChart` (fields go to `Category`, measures to `Y`);
  - table → `tableEx` (everything goes to `Values`).
- Layout: a 1280×720 page with a 24 px margin; cards in a top row 120 px high; other visuals in a 2-column grid below.
- Measure binding:
  - `existing` measures bind to their own table;
  - new measures (`agg` or `dax`) go into `definition/reportExtensions.json` as report-level measures, on the table of their column (or the first table in the visual for `dax`);
  - visuals bind to new measures with `"Schema": "extension"` in `SourceRef`.

- [ ] **Step 1: Failing tests** (after `copy_project` and `write_page` on a `tmp_path` copy of the fixture):
  - the original fixture's `pages.json` is byte-identical;
  - the copy's `pageOrder` has 2 entries;
  - the new bar's `visual.json` has `visualType == "clusteredBarChart"` and a `Category` projection with `queryRef` `Product.Category`;
  - a second `copy_project` call returns the same folder.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5 (human gate, required):** run on a copy of the user's real project, then open `fl-Copilot Power BI/Copilot Power BI.pbip` in Power BI Desktop. The new page must open and its visuals render, report measures included. If Desktop rejects `reportExtensions.json`, save one report measure in Desktop, copy that file's shape, and add the shape to the test.
- [ ] **Step 6:** Commit `feat(pbir): write a checked page into a project copy`.

### Task 8: Excel / CSV with DuckDB

**Files:** Create `scripts/sheets.py`, `tests/fixtures/shop.csv` (20 made-up rows: `Order Date,Channel,Category,Amount`), `tests/test_sheets.py`

**Interfaces:**
- Produces:
  - `sheets.schema(path: str) -> dict`: same shape as `pbi.schema`. One table per CSV (named after the file stem), or per `.xlsx` sheet via DuckDB's `excel` extension. Types map to `dateTime|int64|double|string`; there are no measures.
  - `sheets.run(v: dict, path: str) -> tuple[str, list | str]`:
    - neutral measures only, run as SQL: `SELECT <fields>, SUM("Amount") AS m1 ... GROUP BY ... ORDER BY m1 DESC LIMIT n`;
    - returns `("OK", rows)`;
    - a `dax` or `existing` measure → `("NOT CHECKED", "not a neutral measure")`.

- [ ] **Step 1: Failing tests:**
  - the schema of `shop.csv` has the 4 columns, with `Order Date` as `dateTime`;
  - a bar of `sum(Amount)` by `shop[Category]`, top 3, returns `"OK"` with totals worked out by hand from the fixture.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** Commit `feat(sheets): describe and check Excel/CSV with DuckDB`.

### Task 9: `fl page` and `fl preview`

**Files:** Create `scripts/page.py`, `tests/test_page.py`. Modify `scripts/fl`; `install.sh` (add `python3 -m pip install --user duckdb`, and if it fails, warn and carry on); and `docs/USING.md` (add a "Report pages" section that links to the design).

**Interfaces:**
- Consumes: everything above, plus `ask.chat(model, system, user)`.
- Produces: `page.build(source: str, request: str, model: str, share_names: bool, write: bool) -> dict`, which returns `{"plan", "results": [(title, status, detail)], "page": name|None, "escalated": bool, "copy": path|None}`. Its flow:
  1. load the schema, relationships and pages, from a `.pbip`/`.Report` path, a `workspace/model` or a `.csv`/`.xlsx` file (Windows paths go through `wslpath`, as in `fl`);
  2. local model → `parse` → `validate` (`native_ok` is true only for Fabric and `.pbip` sources);
  3. check each visual with `check.run` (or `sheets.run`);
  4. if parse or validate failed, or any visual is `ERROR`, and `escalate.target()` is set, escalate once:
     - send the request, the schema and the errors, masked unless `share_names` or `is_local`;
     - unmask the reply, then re-validate and re-check;
     - `log` the attempt;
  5. if `write` is set and the source is a `.pbip`, write only the visuals that are not `ERROR` into the copy.
- CLI: `page.py --model M [--share-names] [--preview] [--show-sent] SOURCE REQUEST` prints a status table, one row per visual, then either the copy's path or the preview numbers.
- Trust evidence (user's request):
  - the escalation `log` record holds `{"time", "target", "masked": bool, "sent": <exact text sent>, "mapping": {real: token}, "reply_ok": bool}`;
  - `--show-sent` prints `sent`, then the mapping table (real name → token, role), then "no data values were sent";
  - with no escalation, `--show-sent` prints "nothing left this PC";
  - `build()` returns `sent` and `mapping` too, so the M2 app can show the same panel.
- `fl` commands:
  - `fl page <.pbip> "request"` writes the page;
  - `fl preview <source> "request"` writes nothing and prints the numbers;
  - `fl page workspace/model` prints "writing pages for a published model comes next; use fl preview";
  - the usage text is updated.

- [ ] **Step 1: Failing tests** (`ask.chat` and `escalate.ask` monkeypatched to canned replies):
  - an invalid first reply followed by a valid escalated reply → `escalated` is true and the plan validates;
  - the masked prompt sent to escalation contains no table or column name, and no data value from the preview rows;
  - the log record's `sent` equals exactly what `escalate.ask` received;
  - `--show-sent` with no escalation prints "nothing left this PC";
  - with `FL_ESCALATE` unset, an invalid reply → no page is written, and the result says why;
  - `ERROR` visuals are not written.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5 (live):**
  - `fl preview tests/fixtures/shop.csv "sales by category and channel"` with v4;
  - `fl page "C:\...\Copilot Power BI.Report" "sales overview: top categories, monthly trend"`, then open the copy in Desktop.
  - Record what worked in the commit message.
- [ ] **Step 6:** `.venv/bin/pytest -q` is all green and `fl ask "hi"` still works. Commit `feat: fl page and fl preview`.

### Task 10: Spike, checking DAX on a local `.pbip` (time-boxed to 2 hours)

**Files:** Create `docs/spikes/2026-12-desktop-local-dax.md`; if the spike works, modify `check.py` (`run` for `pbip` sources).

- [ ] **Step 1:** With the project open in Power BI Desktop, find the local engine's port. It's in `msmdsrv.port.txt` under Desktop's workspaces folder; for the Store app that's `%USERPROFILE%\Microsoft\Power BI Desktop Store App\AnalysisServicesWorkspaces`.
- [ ] **Step 2:** From WSL, run `powershell.exe` with the ADOMD client to execute `EVALUATE ROW("x", 1)` on `localhost:<port>`.
- [ ] **Step 3:** If that works, `check.run` for `pbip` sources tries it first and falls back to `NOT CHECKED` when Desktop isn't open. Test this with a monkeypatched runner. Either way, write the findings in the spike doc, then commit.

---

**Execution:** each task follows `ecc:tdd-workflow` (red → green → refactor), and `ecc:python-review` runs before each commit. After Task 9, the `ecc:code-reviewer` agent reviews the whole branch once.
