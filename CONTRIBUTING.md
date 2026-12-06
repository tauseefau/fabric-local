# Contributing

The model only gets better with better examples. You can help in four ways.

## 1. Report a bad answer

Open an issue (GitHub) or a discussion (Hugging Face model page) with the question,
what the model said, and the correct answer or the doc that has it.
These become eval tasks first, so every new version is tested against them.

## 2. Add training examples

Examples go to the dataset repo, not to this code repo:
https://huggingface.co/datasets/tauseefau/fabric-agent-data

- Format: one JSON object per line, `{"messages": [...], "tools": [...]}`, the same
  shape as `train_v3.jsonl` (system, user, assistant tool calls, tool results, final answer).
- Put new rows in `contrib/<your-handle>-<topic>.jsonl` and open a pull request
  on the dataset repo (Hugging Face: "Community" → "New pull request", or
  `huggingface-cli upload ... --create-pr`).
- The final answer must come from the tool results in the same transcript.
  Answers that are not grounded are dropped.
- Never include secrets, tokens, emails, tenant/workspace IDs or customer data.
  Run `python3 scripts/scrub_public.py` on recorded data first, with your own names
  and hosts listed in `scrub_words.txt` (`pattern => replacement`, one per line).
  It replaces every tenant GUID with a placeholder.
- Easiest way to produce good rows: `scripts/teach.py record` against a test
  workspace you own (read-only commands only), then `teach.py build`.

## 3. Train and share a better model

Train with the README steps on `train_v3.jsonl` plus `contrib/*.jsonl`, then run
`scripts/eval_agent.py` and post the three numbers (answered, used a tool, grounded).
A new version is published only if it beats the current one on the held-out tasks
and does not lose ground on any of them by more than one task.

## 4. Sponsor a training run

GPU time and teacher-model calls cost money. [buymeacoffee.com/fabriclocal](https://buymeacoffee.com/fabriclocal)
pays for them; each version's scores are published here.

## Code changes

Normal pull requests on this repo. Keep `agent.py` read-only by default.
