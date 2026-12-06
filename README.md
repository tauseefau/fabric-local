# fabric-local

A small, local Microsoft Fabric assistant you can run with Ollama, and the code to
train it further. It answers Fabric questions by calling tools (search the Fabric
skill docs, read a doc, grep, run read-only `fab`/`az` commands) and then answering
from what it found. It also writes T-SQL and DAX from a given schema.

| | |
|---|---|
| Model (GGUF, Ollama) | https://huggingface.co/tauseefau/fabric-local-4b-GGUF |
| Training data | https://huggingface.co/datasets/tauseefau/fabric-agent-data |
| Base model | Qwen/Qwen3-4B-Instruct-2507 (Apache 2.0) |

## What it can do today

| It can | Not yet |
|---|---|
| Answer Fabric / Power BI how-to questions from Microsoft's Skills for Fabric docs, naming the file | Build report pages and visuals (planned, see [docs/USING.md](docs/USING.md#roadmap-dashboards-with-only-this-model)) |
| Look around a workspace with read-only `fab` / `az` commands | Complex DAX (rolling periods, new-customer logic): about 1 in 4 correct |
| Write DAX from a published semantic model's real schema, run it, and print `OK` or the Power BI error | Work as the main model of an agent app (opencode, Hermes): run it as a helper |
| Write DAX from a local Power BI project (`.pbip` with TMDL), for you to run in Desktop | Change your tenant: by design it only runs read-only commands |
| Give commands that change things (refresh, deploy) without running them | |
| Say "the docs don't cover this" instead of guessing | |

Runs on a 4 GB GPU. Only your own `fab` / `az` calls leave the machine.

```bash
fl ask "What items are in the workspace sales-dev?"
fl dax sales-dev/sm_sales "Sales for each sales channel and its share of the total"
fl dax "C:\Users\me\Documents\Sales.Report" "Top 5 categories by sales"     # local .pbip project
```

`scripts/fl` is a short wrapper; setup in [docs/USING.md](docs/USING.md).

## Use it

One command (needs Ollama running, Python 3.10+, git):

```bash
curl -fsSL https://raw.githubusercontent.com/tauseefau/fabric-local/main/install.sh | bash
```

Or by hand:

```bash
ollama pull hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M
ollama run  hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M
```

**Full setup guide** (Fabric skills to download, tenant login, DAX checking, using it from an agent): [docs/USING.md](docs/USING.md).

Best results come from the tool loop. It reads Microsoft's Skills for Fabric
([microsoft/skills-for-fabric](https://github.com/microsoft/skills-for-fabric)) from the Claude Code plugin cache, or from a
git clone set in `FABRIC_SKILLS_CACHE=<clone>/plugins`, and needs `nomic-embed-text` in Ollama:

```bash
ollama pull nomic-embed-text
python3 scripts/agent.py --model hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M \
  "How do I list the tables in a lakehouse with the fab CLI?"
```

Only read-only commands run without asking. `--auto-deny` refuses everything else.

## Results (v4, held-out agent tasks)

| Test set | Model | answered | used a tool | grounded |
|---|---|---|---|---|
| 30 tasks (v3 set) | **v4** | **100%** | 100% | **100%** |
| | v3 | 77% | 97% | 77% |
| | teacher (DeepSeek v4.1 flash) | 100% | 100% | 87% |
| 89 new tasks | **v4** | **100%** | 100% | **96%** |
| | v3 | 90% | 100% | 83% |

DAX on a live semantic model (98 held-out requests, runs and judged correct):
v4 25/98. Training on 200–307 verified DAX rows (v5, v6) lifted this to 27–33/98
but cut grounded agent answers to 77–88%, so v4 stays the published model.

Full notes on the model card.

## Train it further

1. Set up (Python 3.11, CUDA GPU):
   ```bash
   uv venv --python 3.11 .venv && . .venv/bin/activate
   uv pip install torch --index-url https://download.pytorch.org/whl/cu124
   uv pip install -r requirements.txt
   ```
2. Get the data:
   ```bash
   huggingface-cli download tauseefau/fabric-agent-data --repo-type dataset --local-dir data/public
   ```
3. Train (bf16 LoRA needs about 18 GB VRAM at 8192 tokens; v4 took about 2 h on one RTX 4090).
   `V=v4 scripts/vast_train.sh` does steps 3–4 on a rented GPU in one go:
   ```bash
   python3 scripts/train_qlora.py --base Qwen/Qwen3-4B-Instruct-2507 --no-4bit \
     --data data/public/train_v4.jsonl --max-len 8192 --out out/qwen3-4b-fabric-lora
   ```
4. Merge, convert to GGUF, load in Ollama: `export_merged.py`, then llama.cpp's
   `convert_hf_to_gguf.py` and `llama-quantize ... Q4_K_M`.
5. Score it: `python3 scripts/eval_agent.py --model <your-ollama-model> --n 30`, then `--split eval2 --n 0`.
   `OLLAMA_URL` points the agent at an Ollama on another machine (e.g. an SSH tunnel to a rented GPU).
   Report all three numbers when you share a new version.

## Scripts

| Script | Job |
|---|---|
| `agent.py` | the tool loop (local Ollama model, or a teacher via OpenRouter) |
| `teach.py` | `tasks` writes tasks, `record` has a teacher model do them, `build` keeps the grounded transcripts |
| `train_qlora.py` | LoRA / QLoRA training on `{messages, tools}` rows, loss on assistant turns only |
| `export_merged.py` | merge the adapter into the base model |
| `eval_agent.py` | score a model on held-out agent tasks |
| `pbi.py` | read a semantic model's schema and run DAX on it (Azure CLI login) |
| `dax_teach.py` | DAX data checked on a live model and by a judge model; `eval` scores a model on 98 held-out requests |
| `scrub_public.py` | strip tenant IDs and personal details before data is shared |
| `ask.py`, `build_dataset.py`, `build_extra.py`, `eval_adapter.py`, `skills.py` | the earlier SQL / DAX / skill-routing data and eval |

Contributing data or a better model: see [CONTRIBUTING.md](CONTRIBUTING.md).
Support GPU time for the next version: [buymeacoffee.com/fabriclocal](https://buymeacoffee.com/fabriclocal).
History of the first 3B build: [docs/v1-3b-notes.md](docs/v1-3b-notes.md).

Not an official Microsoft product. Code: Apache 2.0.
