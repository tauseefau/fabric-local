#!/usr/bin/env python3
"""Merge the LoRA adapter into its base model on CPU and save HF safetensors.

Done on CPU deliberately: an fp16 3B model needs ~6.2 GB, which does not fit
alongside the 4 GB GPU workload, but the machine has enough system RAM.

    python3 scripts/export_merged.py --adapter out/qwen3b-fabric-lora \
        --base Qwen/Qwen2.5-3B-Instruct --out out/qwen3b-fabric-merged

Then convert to GGUF with llama.cpp (see README.md) and `ollama create`.
"""
import argparse
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from peft import PeftModel


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    print("Loading base on CPU in fp16 (~6 GB RAM)...")
    model = AutoModelForCausalLM.from_pretrained(
        args.base,
        torch_dtype=torch.float16,
        device_map={"": "cpu"},
        low_cpu_mem_usage=True,
        trust_remote_code=False,
    )
    print("Loading and merging LoRA adapter...")
    model = PeftModel.from_pretrained(model, args.adapter, device_map={"": "cpu"})
    model = model.merge_and_unload()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out, safe_serialization=True, max_shard_size="4GB")
    tokenizer = AutoTokenizer.from_pretrained(args.base)  # training never changes it; adapter copy may be transformers-5 format
    tokenizer.save_pretrained(out)
    print(f"Merged HF model saved to {out}")
    print("Next: python3 llama.cpp/convert_hf_to_gguf.py <out> --outfile model.f16.gguf "
          "&& llama-quantize model.f16.gguf model-q4_k_m.gguf Q4_K_M")


if __name__ == "__main__":
    main()
