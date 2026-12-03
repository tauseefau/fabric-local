#!/usr/bin/env python3
"""QLoRA fine-tune a 3B instruction model on the schema-grounded dataset.

Runs entirely on the local GTX 1650 Ti 4 GB: NF4 base + LoRA adapters +
paged 8-bit Adam + gradient checkpointing. No TRL dependency (the SFTTrainer
API moves often); a small custom Dataset/collator keeps it predictable.

    python3 scripts/train_qlora.py --base Qwen/Qwen2.5-3B-Instruct \
        --data data/train.jsonl --out out/qwen3b-fabric-lora

Smoke test (validates the whole pipeline in ~2 steps):
    python3 scripts/train_qlora.py --smoke
"""
import argparse
import inspect
import json
import os
from pathlib import Path

import torch
from torch.utils.data import Dataset
from transformers import (AutoModelForCausalLM, AutoTokenizer,
                          BitsAndBytesConfig, Trainer, TrainingArguments)
from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training

ROOT = Path(__file__).resolve().parent.parent


class InstructionDataset(Dataset):
    """Loss on assistant turns only. Rows are {system,user,assistant} or {messages[,tools]} (agent transcripts)."""

    def __init__(self, path, tokenizer, max_len):
        self.items = []
        skipped = 0
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            ex = json.loads(line)
            messages = ex.get("messages") or [{"role": "system", "content": ex["system"]},
                                              {"role": "user", "content": ex["user"]},
                                              {"role": "assistant", "content": ex["assistant"]}]
            for m in messages:  # some templates (LFM2.5) need arguments as a mapping, not a JSON string
                for c in m.get("tool_calls") or []:
                    if isinstance(c["function"].get("arguments"), str):
                        c["function"]["arguments"] = json.loads(c["function"]["arguments"] or "{}")
            tools = ex.get("tools")
            render = lambda msgs, gen: tokenizer.apply_chat_template(
                msgs, tools=tools, tokenize=False, add_generation_prompt=gen)
            text = render(messages, False)
            enc = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
            ids = enc["input_ids"]
            if len(ids) > max_len:  # never truncate: a cut-off transcript teaches the wrong ending
                skipped += 1
                continue
            labels = [-100] * len(ids)
            for k, m in enumerate(messages):
                if m["role"] != "assistant":
                    continue
                # character spans, so tokens that merge across the prompt/answer boundary are not lost
                a, b = len(render(messages[:k], True)), len(render(messages[:k + 1], False))
                for t, (s, e) in enumerate(enc["offset_mapping"]):
                    if e > a and s < b:
                        labels[t] = ids[t]
            if all(l == -100 for l in labels):
                skipped += 1
                continue
            self.items.append({"input_ids": ids, "labels": labels, "attention_mask": [1] * len(ids)})
        self.skipped = skipped

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]


def collate(features, pad_id):
    n = max(len(f["input_ids"]) for f in features)
    ids, labels, mask = [], [], []
    for f in features:
        p = n - len(f["input_ids"])
        ids.append(f["input_ids"] + [pad_id] * p)
        labels.append(f["labels"] + [-100] * p)
        mask.append(f["attention_mask"] + [0] * p)
    return {
        "input_ids": torch.tensor(ids, dtype=torch.long),
        "labels": torch.tensor(labels, dtype=torch.long),
        "attention_mask": torch.tensor(mask, dtype=torch.long),
    }


class AnswerOnlyTrainer(Trainer):
    """Run lm_head only where labels count: full 8k x 152k-vocab logits do not fit in 24 GB."""

    def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
        labels = inputs.pop("labels")
        core = model.get_base_model()
        hidden = core.model(**inputs).last_hidden_state[:, :-1]
        target = labels[:, 1:]
        keep = target != -100
        logits = core.lm_head(hidden[keep]).float()
        loss = torch.nn.functional.cross_entropy(logits, target[keep], reduction="sum")
        return loss / (num_items_in_batch if num_items_in_batch is not None else keep.sum())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--data", default=str(ROOT / "data" / "train.jsonl"))
    ap.add_argument("--out", default=str(ROOT / "out" / "qwen3b-fabric-lora"))
    ap.add_argument("--max-len", type=int, default=1024)
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--accum", type=int, default=8)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--no-4bit", action="store_true", help="bf16 LoRA (needs ~24 GB, e.g. a rented 4090)")
    ap.add_argument("--smoke", action="store_true", help="2 steps, tiny subset")
    args = ap.parse_args()

    if not torch.cuda.is_available():
        raise SystemExit("CUDA GPU not visible to PyTorch — cannot QLoRA-train on CPU.")

    print(f"GPU: {torch.cuda.get_device_name(0)}  "
          f"VRAM: {torch.cuda.get_device_properties(0).total_memory / 1e9:.2f} GB")

    tokenizer = AutoTokenizer.from_pretrained(args.base, use_fast=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"

    train_ds = InstructionDataset(args.data, tokenizer, args.max_len)
    print(f"Train examples: {len(train_ds)} (skipped {train_ds.skipped} over-length)")
    if len(train_ds) == 0:
        raise SystemExit("No usable training examples.")
    if args.smoke:
        train_ds.items = train_ds.items[:16]
        print("SMOKE MODE: using 16 examples, 2 steps")

    bf16 = torch.cuda.get_device_capability(0)[0] >= 8  # Ampere+; the local 1650 Ti stays fp16
    half = torch.bfloat16 if bf16 else torch.float16
    if args.no_4bit:
        model = AutoModelForCausalLM.from_pretrained(args.base, torch_dtype=torch.bfloat16, device_map={"": 0})
        model.config.use_cache = False
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    else:
        bnb = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=half,
        )
        model = AutoModelForCausalLM.from_pretrained(
            args.base,
            quantization_config=bnb,
            torch_dtype=half,
            device_map={"": 0},
            trust_remote_code=False,
        )
        model.config.use_cache = False
        model = prepare_model_for_kbit_training(
            model, use_gradient_checkpointing=True)

    lora = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj",
                        "out_proj", "in_proj", "w1", "w2", "w3"],  # LFM2 names; absent names are ignored
    )
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    targs = TrainingArguments(
        output_dir=args.out,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        num_train_epochs=1 if args.smoke else args.epochs,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        # transformers 5 dropped warmup_ratio; there a float warmup_steps is the ratio
        **({"warmup_ratio": 0.03} if "warmup_ratio" in inspect.signature(TrainingArguments).parameters
           else {"warmup_steps": 0.03}),
        max_grad_norm=0.3,
        weight_decay=0.0,
        optim="adamw_torch" if args.no_4bit else "paged_adamw_8bit",
        fp16=not bf16,
        bf16=bf16,
        gradient_checkpointing=True,
        gradient_checkpointing_kwargs={"use_reentrant": False},
        logging_steps=2 if args.smoke else 10,
        save_strategy="no" if args.smoke else "epoch",
        save_total_limit=2,
        report_to="none",
        remove_unused_columns=False,
        dataloader_num_workers=0,
        max_steps=2 if args.smoke else -1,
    )
    trainer = AnswerOnlyTrainer(
        model=model,
        args=targs,
        train_dataset=train_ds,
        data_collator=lambda f: collate(f, tokenizer.pad_token_id),
    )
    trainer.train()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out)
    tokenizer.save_pretrained(out)
    print(f"LoRA adapter saved to {out}")
    print(f"Peak VRAM: {torch.cuda.max_memory_allocated() / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
