# Fabric LoRA on a 4 GB GPU

## First, the important correction

**Ollama cannot fine-tune.** It is an inference server. "QLoRA" is a *training
method*, not a model you download into Ollama. The pipeline is:

```
schema contract ──> synthetic examples ──> QLoRA in Python/PyTorch
                                              │
                                              ▼
                                   merge ──> GGUF ──> ollama create
```

Your machine (observed 2026-12-02):

| Item | Value |
|---|---|
| GPU | GTX 1650 Ti, 4 GB, driver 555.99 / CUDA 12.5 |
| Ollama | Docker container on `127.0.0.1:11434` |
| Current models | `llama3.2:3b`, `lfm3:1.7b`, `lfm2.5-2.6b`, `nomic-embed-text` |
| Fabric CLI | `fab` 1.9.0 |
| Schema source | `~/fabric-airgap/contract.json` (29 tables, 0 rows) |
| Python | 3.14 system; venv here uses 3.11 via `uv` |

Base model chosen: **Qwen/Qwen2.5-3B-Instruct** (ungated, no HF token needed,
good at strict structured output). Your existing `llama3.2:3b` is gated on Hugging
Face and there is no token on this machine, so it cannot be downloaded in fp16
for merging. If you add an HF token, change `--base` in the commands below.

## Status (verified 2026-12-02)

A first adapter is trained, exported and **running in Ollama as `fabric-sql:3b`**
(1.93 GB, Q4_K_M). Measured:

| Metric | Value |
|---|---|
| Dataset | 363 train / 33 eval examples, schema-only |
| Training | 92 steps, 2 epochs, 2h 29m, final loss 0.0007 |
| Peak VRAM | 4.14 / 4.29 GB |
| Held-out exact match | 12 / 12 |
| Ollama end-to-end | held-out SQL exact match + gold-layer join exact match |

Caveat: the eval set is generated from the same templates, so 12/12 measures
**format adherence**, not real-world generality. Add real team prompts before
trusting this in production.

## What this first LoRA learns

Narrow and testable: given a schema-only contract, turn a natural-language
request into one valid, bracket-quoted T-SQL query for the Fabric SQL endpoint
(or one `fab` schema/listing command). **No row values ever enter training data.**

## Steps

### 0. Environment (one time)

```bash
cd ~/fabric-lora
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python torch --index-url https://download.pytorch.org/whl/cu124
uv pip install --python .venv/bin/python -r requirements.txt
source .venv/bin/activate
```

### 1. Build the dataset

```bash
python3 scripts/build_dataset.py --contract ../fabric-airgap/contract.json
```

Writes `data/train.jsonl` and `data/eval.jsonl`. Inspect a few:

```bash
head -2 data/train.jsonl | python3 -m json.tool
```

### 2. Smoke test the training pipeline (~2 steps)

```bash
python3 scripts/train_qlora.py --smoke
```

If this OOMs on 4 GB, lower `--max-len` to 768 and `--lora-r` to 8.

### 3. Full training

```bash
python3 scripts/train_qlora.py \
  --base Qwen/Qwen2.5-3B-Instruct \
  --data data/train.jsonl \
  --out out/qwen3b-fabric-lora \
  --epochs 2 --lr 1e-4 --accum 8 --max-len 1024
```

Adapter lands in `out/qwen3b-fabric-lora`.

### 4. Merge and export to Ollama

Option A — merge on CPU, export a self-contained GGUF (most reliable):

```bash
python3 scripts/export_merged.py \
  --base Qwen/Qwen2.5-3B-Instruct \
  --adapter out/qwen3b-fabric-lora \
  --out out/qwen3b-fabric-merged

# sentencepiece is required by the converter and is already installed in the venv.
# Prebuilt llama.cpp tools are already in tools/ (no compiler needed on this box):
#   tools/llama-src/convert_hf_to_gguf.py + conversion/ + gguf-py/
#   tools/llama-b12910/llama-quantize
python3 tools/llama-src/convert_hf_to_gguf.py out/qwen3b-fabric-merged \
  --outfile out/model.f16.gguf --outtype f16
LD_LIBRARY_PATH=tools/llama-b12910 tools/llama-b12910/llama-quantize \
  out/model.f16.gguf out/model-q4_k_m.gguf Q4_K_M
```

Create the Ollama model:

```
# Modelfile
FROM ~/fabric-lora/out/model-q4_k_m.gguf
SYSTEM """
You are a Fabric lakehouse SQL assistant. Return only one fenced SQL block.
"""
PARAMETER num_ctx 2048
PARAMETER temperature 0
```

```bash
docker cp Modelfile ollama:/tmp/Modelfile
docker cp out/model-q4_k_m.gguf ollama:/tmp/model-q4_k_m.gguf
docker exec ollama ollama create fabric-sql:3b -f /tmp/Modelfile
```

Option B — keep the adapter separate (smaller artifact, less reliable across
runners):

```bash
python3 tools/llama-src/convert_lora_to_gguf.py \
  out/qwen3b-fabric-lora \
  --base Qwen/Qwen2.5-3B-Instruct \
  --outfile out/adapter.gguf
```

```
FROM qwen2.5:3b-instruct
ADAPTER /tmp/adapter.gguf
```

### 5. Evaluate

```bash
curl -s http://127.0.0.1:11434/api/generate -d '{
  "model":"fabric-sql:3b",
  "prompt":"What are total sales by territory name?\n",
  "stream":false
}'
```

Compare against `data/eval.jsonl`: every assistant answer there is a fenced SQL
block, so a quick check is "does the output parse as SQL and only mention tables
from the system prompt?"

## Honest limits

- This teaches **format and schema grounding**, not Fabric API knowledge. Keep
  the skill docs as runtime context; don't expect a 3B LoRA to replace them.
- Synthetic examples come from templates. They will overfit to these phrasings.
  Add 20–50 real prompts from your team before trusting it in-house.
- "All Fabric skills" in one 3B LoRA is not realistic. Do one task per adapter.
- Never train on row values. `fabric-airgap/broker.py` exists specifically to
  stop data dumps reaching the LLM; keep that guard in the serving path.
