# powerbi-local skill Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A skill any agent can install that writes DAX with the local fabric-local model from a Desktop, PBIP or workspace schema, and checks it by running it.

**Architecture:** ask.py gains schema sources (`--pbip`, `--schema`) next to the existing `--semantic-model`; it prints a check query when it cannot run the check itself, which the agent runs through powerbi-modeling-mcp for Desktop. SKILL.md carries the workflow; `.claude-plugin/` makes the repo a Claude Code plugin marketplace.

**Tech Stack:** Python 3.11 stdlib, Ollama, existing pbi.py / dax_teach.py, Agent Skills SKILL.md format.

**Spec:** docs/superpowers/specs/2026-12-05-powerbi-local-skill-design.md

## Global Constraints
- Default model: `hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M`.
- Unchecked DAX is printed with the line `NOT CHECKED` and the exact check query to run.
- No writes to models or PBIP files anywhere in code; SKILL.md requires asking first.
- State measured accuracy in SKILL.md: 25/98 correct, 53/98 run, unchecked (v4).
- Tests follow the repo convention: assert self-checks run by `python3 scripts/<file>.py --self-test` or `__main__` (no pytest in the venv).
- Never commit `demo/`, `data/`, or anything with tenant/workspace GUIDs.

## Review Focus
- PBIP path given as the project folder, the `.SemanticModel` folder, or the `.pbip` file: all three must work (Task 1 test).
- PBIP folder with no `.SemanticModel` (report-only, live-connected): clear error, not a traceback (Task 1 test).
- Model answer with no ```dax block: print `NO DAX IN ANSWER`, no check query (Task 2 test).
- `--schema` file not matching pbi.schema shape: error naming the expected keys (Task 2 test).
- `--semantic-model` plus `--pbip`: schema from PBIP, check on workspace (Task 2 test via function, no network).

---

### Task 1: PBIP schema reader in pbi.py

**Files:** Modify `scripts/pbi.py`

**Interfaces:** Produces `pbip_parts(path: str) -> dict[str, str]` returning `{"definition/tables/X.tmdl": text}` for use with existing `schema(parts)`.

- [ ] Step 1: Add self-checks to `pbi.py` `__main__` block (before argv use, so `python3 scripts/pbi.py selftest` runs them): build a temp dir `Proj/Sales.SemanticModel/definition/tables/fact_sales.tmdl` with the existing fixture TMDL, plus `Proj/Sales.pbip`; assert `schema(pbip_parts(p))` equals the existing expected dict for p in (Proj, Proj/Sales.SemanticModel, Proj/Sales.pbip); assert a dir with no `.SemanticModel` raises `ValueError` whose message contains "no .SemanticModel".
- [ ] Step 2: Run `python3 scripts/pbi.py selftest` → fails (NameError pbip_parts).
- [ ] Step 3: Implement `pbip_parts`: resolve `.pbip` file to its parent; if the path itself ends in `.SemanticModel` use it, else glob exactly one `*.SemanticModel` (more than one → ValueError listing them); read `definition/tables/*.tmdl`.
- [ ] Step 4: Run `python3 scripts/pbi.py selftest` → prints `self-test ok`.
- [ ] Step 5: Commit `scripts/pbi.py` — "pbi: read schema from a PBIP folder".

### Task 2: ask.py schema sources and check output

**Files:** Modify `scripts/ask.py:56-80`

**Interfaces:** Consumes `pbi.pbip_parts`, `pbi.schema`, `pbi.ids`, `pbi.definition`, `dax_teach.dax_system/extract/run_check/check_query`. Produces CLI: `ask.py --dax "<request>" [--pbip PATH | --schema FILE] [--semantic-model WS/MODEL]`, and `dax_report(dax: str, checked: tuple|None) -> str`.

- [ ] Step 1: Add `--self-test` handling in ask.py: assert `dax_report("", None) == "NO DAX IN ANSWER"`; assert `dax_report("[x] = 1", None)` starts with `NOT CHECKED` and contains `check_query("[x] = 1")`; assert `dax_report("[x] = 1", (True, [{"v": 1}]))` starts with `OK`; assert `(False, "bad col")` gives a line starting `ERROR` containing "bad col"; assert loading a schema JSON `{"tables": []}` (no "measures") raises ValueError mentioning `tables` and `measures`.
- [ ] Step 2: Run `python3 scripts/ask.py x --self-test` → fails.
- [ ] Step 3: Implement: `--pbip`, `--schema` (mutually exclusive), keep `--semantic-model`; schema source order pbip > schema file > semantic-model; check runs only with `--semantic-model`; default `--model` becomes the hf.co v4 name; output answer then `dax_report(...)`.
- [ ] Step 4: Run self-test → `self-test ok`. Then live: `python3 scripts/ask.py --dax "Total sales by year" --semantic-model retail-demo-dev/sm_retail` prints `OK`/`ERROR` (needs Ollama + az login; record output in the commit message).
- [ ] Step 5: Commit `scripts/ask.py`.

### Task 3: SKILL.md, plugin manifests, README

**Files:** Create `skills/powerbi-local/SKILL.md`, `.claude-plugin/marketplace.json`, `.claude-plugin/plugin.json`; Modify `README.md`.

- [ ] Step 1: SKILL.md frontmatter `name: powerbi-local`, description triggers on writing DAX measures/queries for a Power BI model with a local model and Power BI/Fabric how-to questions. Body sections: Setup (Ollama, `ollama pull` model + nomic-embed-text, clone repo, python 3.11, `az login` only for workspace); Pick the schema source (Desktop open → powerbi-modeling-mcp: connect, list tables/columns/measures, write pbi.schema-shaped JSON, `--schema`; PBIP → `--pbip`; published → `--semantic-model`); Check (Desktop: run the printed check query with the MCP's DAX query operation; workspace: automatic); Rules (show check result with every answer, one retry including the error text, then hand back; never write to model/PBIP without asking; quote accuracy); How-to questions → `agent.py`.
- [ ] Step 2: `.claude-plugin/plugin.json` {name "fabric-local", description, version "0.1.0", skills "./skills"}; `marketplace.json` listing that plugin with source "./".
- [ ] Step 3: Validate: `python3 -c` json.load both files; `claude plugin validate .` if available.
- [ ] Step 4: README "Use it in your agent" section: Claude Code `/plugin marketplace add tauseefau/fabric-local` then `/plugin install fabric-local@fabric-local`; others copy `skills/powerbi-local` into their skills folder and clone the repo.
- [ ] Step 5: Commit and push to origin and forgejo.
