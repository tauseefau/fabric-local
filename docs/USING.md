# Using fabric-local

fabric-local is a 4B model that runs on your own machine with Ollama. It is meant for Power BI and
Microsoft Fabric developers who want help without sending their schema or questions to a cloud model.

## What it can and cannot do

| Job | How well (v4, measured) |
|---|---|
| Answer Fabric / Power BI "how do I" questions by reading Microsoft's Fabric skill docs | answered 30 of 30 held-out tasks with a tool; 93–100% grounded (every command and flag comes from the docs) |
| Write a DAX measure or query from a semantic model's schema | 53 of 98 held-out requests ran on a live model; 25 of 98 were judged correct. **Always run the DAX before you trust it** (`ask.py` does this for you on a published model). |
| Write T-SQL from a given schema | fine for simple queries; check them |
| Write DAX from a local Power BI project (.pbip) | same model quality; nothing runs it, so the answer is marked `NOT CHECKED`: run it in Desktop |
| Say when Microsoft's docs don't cover something | yes: it searches, finds nothing, and says so instead of guessing |
| Build a report or publish to Fabric by itself | **not yet** (see the roadmap below) |

## Quick install (one command)

With [Ollama](https://ollama.com) running, Python 3.10+ and git:

```bash
curl -fsSL https://raw.githubusercontent.com/tauseefau/fabric-local/main/install.sh | bash
```

It gets this code into `~/fabric-local`, Microsoft's Skills for Fabric into `~/skills-for-fabric` (or uses Claude Code's
copy), downloads the model and the embedding model, adds the `fl` command, and indexes the docs for search
(once: 10–20 minutes on a small GPU). Run it again to update.
On Windows, run it in WSL. Steps 1–3 below do the same by hand.

## 1. Install the model

You need [Ollama](https://ollama.com). A GPU with 4 GB of VRAM is enough (about 50 tokens/s on a GTX 1650 Ti);
a CPU works, slowly.

```bash
ollama pull hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M
ollama pull nomic-embed-text          # used to search the Fabric docs
ollama run hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M "What is a lakehouse shortcut?"
```

On a 4 GB GPU Ollama may put part of the model on the CPU. To force it all onto the GPU:

```bash
printf 'FROM hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M\nPARAMETER num_gpu 99\n' > Modelfile.gpu
ollama create fabric-local:gpu -f Modelfile.gpu
ollama ps        # PROCESSOR should say 100% GPU
```

Then use `fabric-local:gpu` as the model name below.

Plain `ollama run` is a chat with no tools. Answers are much better through the tool loop in step 5.

## 2. Get the code

```bash
git clone https://github.com/tauseefau/fabric-local.git
cd fabric-local
```

The scripts used below (`agent.py`, `ask.py`, `pbi.py`) need only Python 3.10+, no packages.
`requirements.txt` is only for training.

## 3. Download the Fabric skills (the docs the model reads)

The model was trained to look things up in Microsoft's **Skills for Fabric**
([microsoft/skills-for-fabric](https://github.com/microsoft/skills-for-fabric), MIT licence), not to memorise them.
It needs a local copy.

**Claude Code users:**

```
/plugin marketplace add microsoft/skills-for-fabric
/plugin install fabric-skills@fabric-collection
/plugin install powerbi-authoring@fabric-collection
```

The scripts find them in `~/.claude/plugins/cache/fabric-collection` with no setting.

**Everyone else (opencode, Codex, plain terminal):**

```bash
git clone https://github.com/microsoft/skills-for-fabric.git ~/skills-for-fabric
export FABRIC_SKILLS_CACHE=~/skills-for-fabric/plugins     # add this to your shell profile
```

Keep them current with `git pull` (or `/plugin update`). The model reads whatever version is there; no retraining needed.

## 4. Optional: connect to your Fabric tenant (read-only)

To let the model look at your real workspaces, and to have `ask.py` run DAX on a published model:

```bash
az login                    # Azure CLI: https://learn.microsoft.com/cli/azure/install-azure-cli
pip install ms-fabric-cli   # Fabric CLI
fab auth login
```

The agent runs read-only commands by itself (`fab ls|get|exists|desc|pwd`, `fab api` GET, `az rest --method get`)
and asks you before anything else. `--auto-deny` refuses everything else without asking.

## 5. Use it

**Questions, through the tool loop:**

```bash
python3 scripts/agent.py --model hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M \
  "How do I list the tables in a lakehouse with the fab CLI?"
python3 scripts/agent.py --model hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M \
  "Which tables and measures does the semantic model sm_sales in workspace sales-dev have?"
```

**DAX, checked on your published model** (needs step 4):

```bash
python3 scripts/ask.py --dax --model hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M \
  --semantic-model "sales-dev/sm_sales" "Year-over-year sales growth %"
```

It reads the model's tables and measures, writes the DAX, runs it on the model, and ends with
`OK: runs on ...` or `ERROR on ...`. On an error, ask again and include the error text, or fix it yourself.
"Runs" is not the same as "correct": check the numbers.

**Just the schema** (to paste elsewhere):

```bash
python3 scripts/pbi.py schema sales-dev sm_sales
```

**Short form:** `scripts/fl` wraps the three commands above (add `scripts/` to your PATH):
`fl ask "question"`, `fl dax workspace/model "request"`, `fl schema workspace/model`.
**Local Power BI project:** give its path instead of `workspace/model`, e.g.
`fl dax "C:\\...\\Sales.Report" "Top 5 categories by sales"` (WSL paths work too). The project must be saved as
.pbip with TMDL. The DAX is written from the local schema and marked `NOT CHECKED`: run it in Power BI Desktop's DAX query view.
`FABRIC_LOCAL_MODEL` picks the Ollama model (e.g. `fabric-local:gpu` from step 1).
In an agent app with a shell mode, such as Hermes's `!`, `!fl dax ...` runs it with no other model involved.

**Ollama on another machine:** `export OLLAMA_URL=http://host:11434`.

Request shapes that work well: "Write a DAX measure for ... in sm_sales", "How do I ... with the Fabric CLI?",
"Which reports in sales-dev use sm_sales?".

## Report pages: `fl page` and `fl preview` (new)

```bash
fl preview sales.xlsx "sales by category and channel"                 # plan + check, prints the numbers
fl preview sales-dev/sm_sales "top 5 products, monthly trend"         # same on a published model
fl page "C:\...\Sales.pbip" "sales overview: top categories, trend"   # writes a new page into a copy
```

The local model plans the page from your model's tables, measures, relationships and existing pages. Every visual's
query then runs before anything is written, and each one gets a status:
- `OK`: the query ran on a published model, on your project open in Power BI Desktop, or on the spreadsheet (DuckDB).
- `ERROR`: the query failed. The visual is never written.
- `NOT CHECKED`: nothing could run it, for example because the project isn't open in Desktop.

`fl page` writes only into a copy, `fl-<Name>/` next to your project, and the original is never touched. Open the copy
in Power BI Desktop. New measures become report measures inside the copy; your semantic model is not changed.
Writing pages for a published model, and building a new Power BI project from Excel, come next.

**Bigger model on failure (optional).** Set `FL_ESCALATE` to any command that reads a prompt on stdin and prints an answer:

```bash
export FL_ESCALATE='claude -p --tools "" --strict-mcp-config --setting-sources ""'   # your Claude Code login
export FL_ESCALATE='ollama run qwen3:32b'                                             # a bigger local model
```

It is used once, and only when a check fails. Before anything is sent to a model that isn't local:
- table, column and measure names are replaced by `T1`, `C2`, `M3`;
- filter values become `V1`;
- no query results are ever included.

`--show-sent` prints exactly what was sent, plus the name-to-token table, or "nothing left this PC". Every send is
also logged in `~/.fabric-local/log/escalations.jsonl`. `--share-names` sends real names (still never values). The
wording of your request is sent as typed, with model names masked.

Design: [analytics harness](superpowers/specs/2026-12-07-analytics-harness-design.md).

## Using it from an agent (opencode, Claude Code, ...)

The model is not a general coding agent. It was trained on its own tool loop (`agent.py`), not on opencode's or
Claude Code's tools, so run it as a helper your agent calls, not as the agent's main model:

- tell your agent the commands in step 5, e.g. "for DAX, run `python3 scripts/ask.py --dax --semantic-model ...`
  and only use DAX that printed OK";
- building reports and publishing needs Microsoft's `powerbi-report-cli` and `semantic-model-authoring` skills
  (step 3) and a stronger main model, for now.

A ready-made `powerbi-local` skill for agents is planned: see
[the design](superpowers/specs/2026-12-05-powerbi-local-skill-design.md).

## Roadmap: dashboards with only this model

A test on 2026-12-05 asked v4 to plan five dashboards (choose visuals, add missing measures) against a live model,
running every measure and every visual on the model:

| | result |
|---|---|
| plans returned as valid JSON | 4 of 5 |
| new measures that ran (one retry with the error text) | 6 of 7 (4 first try, 2 after retry) |
| visuals that used real fields | 11 of 16 |
| of those, visuals whose query ran | 11 of 11 |

v4 picks sensible visuals and fields, and a run-then-retry loop gets most measures working. Weak spots: some
measures run but are wrong (an "average order value" divided the wrong things), it sometimes repeats an existing
measure under a new name, and table visuals mix columns into the measure list.

The plan: the model writes a small dashboard plan and the measures; plain code (no AI) turns the plan into a
Power BI report (PBIR) with the measures inside the report; every query runs before it goes in; and
`fab import` publishes it after you confirm. The model never edits your semantic model.
Contributions welcome: see [CONTRIBUTING.md](../CONTRIBUTING.md).
