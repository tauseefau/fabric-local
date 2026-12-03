#!/usr/bin/env python3
"""Quick local eval of the trained adapter (no Ollama / GGUF needed yet).

Loads the NF4 base + LoRA on the 4 GB GPU, runs a handful of held-out prompts
and prints normalized exact-match plus side-by-side samples.

    python3 scripts/eval_adapter.py --adapter out/qwen3b-fabric-lora --limit 10
"""
import argparse
import json
import re
from pathlib import Path

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel

from collections import Counter

from build_dataset import bad_identifiers, task_of
from build_extra import HOLDOUT_SKILLS, bad_dax

ROOT = Path(__file__).resolve().parent.parent


def norm(s):
    return re.sub(r"\s+", " ", s.strip().lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--adapter", help="omit to score the untuned base model")
    ap.add_argument("--eval", default=str(ROOT / "data" / "eval.jsonl"))
    ap.add_argument("--limit", type=int, default=None, help="default: all eval rows")
    args = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(args.base)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                             bnb_4bit_use_double_quant=True,
                             bnb_4bit_compute_dtype=torch.float16)
    model = AutoModelForCausalLM.from_pretrained(
        args.base, quantization_config=bnb, torch_dtype=torch.float16,
        device_map={"": 0})
    if args.adapter:
        model = PeftModel.from_pretrained(model, args.adapter)
    model.eval()

    rows = [json.loads(l) for l in Path(args.eval).read_text().splitlines() if l.strip()]
    rows = rows[:args.limit]
    hits, valid, total = Counter(), Counter(), Counter()
    for i, ex in enumerate(rows):
        messages = [{"role": "system", "content": ex["system"]},
                    {"role": "user", "content": ex["user"]}]
        prompt = tok.apply_chat_template(messages, tokenize=False,
                                         add_generation_prompt=True)
        inputs = tok(prompt, return_tensors="pt").to(model.device)
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=256, do_sample=False,
                                 pad_token_id=tok.pad_token_id)
        text = tok.decode(out[0][inputs["input_ids"].shape[1]:],
                          skip_special_tokens=True)
        task = task_of(ex)
        if task == "router" and ex["assistant"] in HOLDOUT_SKILLS:
            task = "router-unseen-skill"  # the skill never appeared in training
        ok = norm(text) == norm(ex["assistant"])
        got = {"system": ex["system"], "assistant": text.strip()}
        bad = bad_identifiers(got) + bad_dax(got)
        total[task] += 1
        hits[task] += ok
        valid[task] += not bad
        print(f"\n--- {i + 1}/{len(rows)} [{task}] exact={ok} ---")
        print("Q:", ex["user"])
        print("Expected:", ex["assistant"][:220].replace("\n", " "))
        print("Got     :", text[:220].replace("\n", " "))
        if bad:
            print("Unknown columns:", bad)
    print("\ntask                  exact   only-real-names")
    for t in sorted(total):
        print(f"{t:20} {hits[t]:3}/{total[t]:<3}  {valid[t]:3}/{total[t]}")
    print(f"{'ALL':20} {sum(hits.values()):3}/{len(rows):<3}  {sum(valid.values()):3}/{len(rows)}")


if __name__ == "__main__":
    main()
