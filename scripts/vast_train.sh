#!/bin/bash
# Runs on a rented GPU (Vast PyTorch template, /venv/main): train version $V (default v5), build the Q4_K_M GGUF, serve it plus the published model (for comparison) with Ollama.
# Copy first:  rsync -az scripts requirements.txt Modelfile.4b tools/llama-src tools/llama-b12910 data/train_${V}.jsonl <host>:fabric-lora/
set -euo pipefail
V=${V:-v5}  # model version: data/train_$V.jsonl -> fabric-local:4b-$V
cd ~/fabric-lora
. /venv/main/bin/activate
mkdir -p data out && { [ -f train_${V}.jsonl ] && mv -f train_${V}.jsonl data/ || true; }
# fail fast on a host with slow internet: the 8 GB base model must download in about 25 min at most
bps=$( (curl -sL -o /dev/null -m 20 -w "%{speed_download}" https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507/resolve/main/model-00002-of-00003.safetensors || true) | cut -d. -f1)  # -m 20 always times out (exit 28) on purpose
echo "HF download speed: $((bps / 1048576)) MB/s"
[ "$bps" -gt 5000000 ] || { echo "too slow (<5 MB/s): rent another machine"; exit 1; }
pip install -q "peft>=0.13" accelerate datasets safetensors sentencepiece

python scripts/train_qlora.py --base Qwen/Qwen3-4B-Instruct-2507 --no-4bit \
  --data data/train_${V}.jsonl --max-len 8192 --out out/qwen3-4b-${V}-lora 2>&1 | tee out/train_${V}.log
python scripts/export_merged.py --base Qwen/Qwen3-4B-Instruct-2507 --adapter out/qwen3-4b-${V}-lora --out out/qwen3-4b-${V}-merged
PYTHONPATH=llama-src/gguf-py python llama-src/convert_hf_to_gguf.py out/qwen3-4b-${V}-merged --outfile out/qwen3-4b-${V}.f16.gguf --outtype f16
LD_LIBRARY_PATH=llama-b12910 llama-b12910/llama-quantize out/qwen3-4b-${V}.f16.gguf out/fabric-local-4b-${V}-Q4_K_M.gguf Q4_K_M

command -v ollama >/dev/null || curl -fsSL https://ollama.com/install.sh | sh
pgrep -x ollama >/dev/null || (nohup ollama serve > out/ollama.log 2>&1 &)
sleep 5
sed "s#^FROM .*#FROM $PWD/out/fabric-local-4b-${V}-Q4_K_M.gguf#" Modelfile.4b > out/Modelfile.${V}
ollama create fabric-local:4b-${V} -f out/Modelfile.${V}
ollama pull hf.co/tauseefau/fabric-local-4b-GGUF:Q4_K_M   # the published model, to compare against
ollama pull nomic-embed-text
echo DONE > out/STATUS_${V}
