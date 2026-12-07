# fabric-local analytics harness: design

Status: draft for approval, 2026-12-07. Development uses the ECC toolkit (user's decision).
Widens [the powerbi-local skill design](2026-12-05-powerbi-local-skill-design.md) from one agent skill to a harness.

## Intent

A tool for **analysts in organisations who build reports for other people**. They describe the report they want;
the harness reads their data sources and existing model and report designs, plans the report with a local model
(a bigger model only when the local one fails), **checks every number before it goes in**, and writes real report
files for their reporting tool. Power BI first, then Tableau, then others.

The promise, in the order we must never break it:

1. **No data leaves.** Data values never go to a cloud model. Names go only masked, unless the analyst switches that on.
2. **No wrong numbers ship unchecked.** Every measure and visual query runs before it is written into a report;
   anything that cannot be run is marked `NOT CHECKED`.
3. **Never touch the analyst's originals.** New pages go into a copy; publishing is a separate confirmed step.

Why: today's AI report helpers (Copilot in Power BI, Fabric data agents, cloud agents with Microsoft's skills) send
schema and data to the cloud and do not verify what they write. Local-first plus checked output is the gap. It is
also the story that attracts sponsors and training examples for the fabric-local models.

## Goals

- One engine with three faces: a CLI (`fl`, exists), a local web app in the browser at `localhost` (milestone 2),
  an MCP plug-in for agent apps (later). A feature built in the engine works in every face.
- Any model: `FABRIC_LOCAL_MODEL` (any Ollama model; fabric-local fine-tunes are the default per GPU size) and
  `FL_ESCALATE` (any command that reads a prompt on stdin and prints an answer: `claude -p ...`, `ollama run <30B>`,
  `llm -m ...`). Unset `FL_ESCALATE` means 100% local.
- Connectors: each source can **describe** itself (tables, columns, types, roles; never values) and **run a query**.
- Reads existing design: relationships, measures (formula, format, description), existing report pages.
- A tool-neutral **report plan**; one **writer** per reporting tool.
- `fl bench <model>`: scores any model on the existing evals, so the data decides which model to recommend and
  whether a bigger fine-tune is worth training.
- Every escalation and failure is logged locally as a candidate training example (opt-in to share).

## Non-goals (for now)

- Editing a semantic model, or existing report pages.
- Publishing without a confirm step.
- Pixel-perfect styling, themes, custom visuals. Pages use a plain grid; the analyst polishes them in the tool.
- A desktop installer (the web app can be wrapped later).
- SharePoint/OneDrive sign-in (milestone 3+; its files are Excel/CSV, so the Excel connector is reused).

## Anti-goals (failure even if it "works")

- Any path where row values or unmasked names reach a cloud model without the analyst turning it on.
- A report that shows a number nobody ran, without saying so.
- Locking the harness to one model, one vendor, or one reporting tool.

## Constraints

- Runs on an analyst laptop: Windows (via WSL) / Linux / macOS, Python 3.10+, Ollama; 4 GB GPU minimum target.
- Install stays one command (`install.sh`), plus at most one Python package per new feature (DuckDB is the first).
- The model never runs write commands; the existing read-only gate in `agent.py` stays.
- Masking is done by code, never by the model.
- Keep the working scripts working: `fl ask|dax|schema` must not regress while the engine grows around them.

## Approaches (decided)

1. **Engine + CLI first, then a local web app, MCP later** - chosen. Keeps today's working pieces; the web app's
   live preview ("here is your page, every number checked, nothing left your PC") is the best demo.
2. Desktop app first - rejected: much bigger build, often blocked by organisation IT.
3. Inside an existing tool (VS Code extension, opencode/Claude Code plug-in) - rejected as the main face: analysts
   work in Power BI/Excel, and a cloud main model in an agent app sees all tool output, breaking promise 1.
   Survives as the later MCP face.

## Design

```
request ──► engine
             ├─ connectors: describe() / query()      Fabric model, .pbip, Excel/CSV, SQL, ...
             ├─ design reader: relationships, measures, pages
             ├─ planner: local model ──(check failed)──► FL_ESCALATE (masked)
             ├─ checker: run every measure / visual query on the source
             └─ writers: plan ──► PBIR (Power BI) │ .twb (Tableau) │ ...
faces: fl CLI │ local web app (preview, approve, create) │ MCP (later)
```

**Report plan** (the contract between planner, checker and writers), JSON:
pages → visuals → {type: card|bar|column|line|table|pie, title, fields, measures, filters, top_n, position}.
Measures in the plan are either:
- **neutral**: `{agg: sum|count|distinctcount|average|min|max, column, filter?}`. Writers turn these into DAX or
  Tableau calcs; the checker runs them as SQL in DuckDB. Works for every source and every tool.
- **native**: a DAX expression, allowed only when the source is a semantic model that can run it.

**Escalation rule** (code, not the model): escalate when a check fails - DAX `ERROR`, invented field or identifier,
code not in the docs excerpt, plan not valid JSON or using fields that do not exist. Escalate once with the masked
error; if it fails again, report the failure. Never escalate on `OK` (wrong-but-runs numbers are on the analyst).

**Masking**: a per-request map `table/column/measure name → T1/C4/M3` plus a role description per column
(date, currency, category with ~N values, id). Built by code from the schema; reversed on the answer.
`--share-names` sends real names (still never values).

## Milestones

**M1 - checked Power BI page from the CLI.**
`fl page <source> "sales overview: top categories, monthly trend, channel split"` → a new page in a copy of the
project. Pages are written only into an existing model: a Fabric semantic model (checks run live, exists) or a
local `.pbip` (`NOT CHECKED` unless the spike below works). Excel/CSV via DuckDB is used in M1 only to describe,
check and preview (user's decision, option B); building a new Power BI model from an Excel file is a later
milestone. Includes the design reader, plan, checker, PBIR writer, masking, `FL_ESCALATE`.

**M2 - local web app.** Same engine. Shows the plan as real charts from the checked numbers; approve / remove /
edit visuals; "Create Power BI page". Escalations and failures visible, with "share as training example" opt-in.
**"What left your PC" panel** (user's request, for trust): for every escalation, the exact text that was sent, shown
next to the same text with real names, plus the mapping table (`Sales[Amount]` → `T2.C3`, role `number`) and a
plain line "no data values were sent". Nothing sent → the panel says "nothing left this PC". Before a send, the
analyst can see the masked text and approve or cancel (setting: always ask / ask once / never ask).

In M1 the CLI already gives the same evidence: the escalation log stores the exact text sent, and
`fl page --show-sent` prints it with the mapping before the result.

**M3+** - in an order to be agreed then: new Power BI project from Excel/CSV, SQL connector, `fl bench`, Tableau writer and reader, MCP face,
SharePoint/OneDrive, more tools.

## Risks / spikes

- **Checking DAX on a local `.pbip`**: needs Power BI Desktop's local engine (it runs one while a file is open) and a
  client that can query it from WSL (likely PowerShell + the ADOMD client). Spike in M1; if it fails, local `.pbip`
  stays `NOT CHECKED`.
- **PBIR format** changes between Desktop releases; the writer targets the version in the analyst's project
  (`version.json`) and is tested by opening the result in Desktop.
- **4B planning quality** (2026-12-05: 4/5 valid plans, 11/16 visuals with real fields). Mitigated by the checker,
  escalation, and bigger local models on bigger GPUs.

## Calls made in the design (check these)

- Fabric semantic model source: M1 plans and checks pages on it (`fl preview`) but writes pages only into a local
  `.pbip`. Writing a new thin report bound to the published model comes right after M1 (it needs a Desktop-saved
  template to copy the exact connection format from).
- Escalation and failure logs: local JSONL under `~/.fabric-local/log/`, never uploaded; sharing is a manual opt-in.
- Masking is on by default whenever `FL_ESCALATE` points outside the machine; off for a local escalation target.

## Left to the builder

Module layout inside `scripts/` (or a package, once the web app needs one), the exact plan JSON schema field names,
PBIR templates per visual type, grid layout algorithm, DuckDB SQL generation, and test fixtures (use a scrubbed copy
of a small `.pbip` and a small Excel file; never the user's originals, never tenant data in the repo).
