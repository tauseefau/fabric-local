#!/usr/bin/env python3
"""Build a schema-grounded Fabric T-SQL / CLI instruction dataset.

Input is the schema-only contract produced by fabric-airgap/contract.py, so no
row values ever enter the training data. Every example gives the model just the
relevant table schemas in the system prompt and asks for one deterministic
answer. Output: data/train.jsonl and data/eval.jsonl of
{system, user, assistant} records.

    python3 scripts/build_dataset.py --contract ../fabric-airgap/contract.json
"""
import argparse
import hashlib
import json
import random
import re
from collections import defaultdict
from pathlib import Path

from build_extra import bad_dax, build_dax, build_docs, build_router
from skills import load_skills

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

SQL_SYSTEM = """You are a Microsoft Fabric lakehouse SQL assistant. Write exactly one valid T-SQL query for the Fabric SQL endpoint.
Use ONLY the tables and columns listed below. Always quote identifiers with square brackets, e.g. [gold].[fact_sales].[line_total].
Return only a single fenced SQL code block. No explanation, no prose, no extra queries.

TABLES
{schema}"""

CLI_SYSTEM = """You are a Microsoft Fabric CLI assistant using the `fab` CLI.
Return exactly one `fab` command that accomplishes the request. Output only a fenced ```bash block with the command. No explanation.

RULES
- Workspace item paths look like: <workspace>.<name>.<ItemType> (e.g. retail-demo-dev.Workspace/retail_lh.Lakehouse)
- Table paths look like: <item>/Tables/<schema>/<table>
- Never print row data; schema and listing commands only.

KNOWN PATHS
{schema}"""


def q(ident):
    return "[" + str(ident).replace("]", "]]") + "]"


def qt(full):
    schema, _, name = full.partition(".")
    return f"{q(schema)}.{q(name)}"


def cols_of(table):
    return {c["name"]: c["type"] for c in table["columns"]}


def schema_block(tables):
    lines = []
    for t in tables:
        coltxt = ", ".join(f"{c['name']}: {c['type']}" for c in t["columns"])
        lines.append(f"- {t['table']}({coltxt})")
    return "\n".join(lines)


def reduced(t, keep):
    """Only the columns an example actually uses — keeps prompts under max_len."""
    return {"table": t["table"],
            "columns": [c for c in t["columns"] if c["name"] in set(keep)]}


def numeric_cols(t):
    return [c["name"] for c in t["columns"]
            if re.match(r"(integer|short|long|decimal|float|double|byte)", c["type"], re.I)]


def text_cols(t):
    return [c["name"] for c in t["columns"]
            if c["type"].lower() in ("string", "text")]


def date_cols(t):
    return [c["name"] for c in t["columns"] if c["type"].lower() in ("timestamp", "date")]


def build(contract, rng):
    by_name = {t["table"]: t for t in contract["tables"]}
    examples = []

    def add(system, user, assistant):
        examples.append({"system": system, "user": user, "assistant": assistant})

    def sql_ex(tables, user, body):
        add(SQL_SYSTEM.format(schema=schema_block(tables)), user, f"```sql\n{body}\n```")

    # 1. Table-level inspection queries.
    inspect_phrasings = [
        "Show me the first 10 rows of {t}.",
        "Give me a preview of {t}.",
        "How many rows are in {t}?",
        "Count the records in {t}.",
    ]
    for t in contract["tables"]:
        name = t["table"]
        for phrase in inspect_phrasings:
            if "many" in phrase or "Count" in phrase:
                body = f"SELECT COUNT(*) AS [row_count] FROM {qt(name)};"
            else:
                body = f"SELECT TOP 10 * FROM {qt(name)};"
            sql_ex([t], phrase.format(t=name), body)

    # 2. Aggregations on numeric columns.
    agg_phrasings = [
        ("What is the average {c} in {t}?", "SELECT AVG({cc}) AS [avg_{c}] FROM {t_};"),
        ("What is the maximum {c} in {t}?", "SELECT MAX({cc}) AS [max_{c}] FROM {t_};"),
        ("What is the minimum {c} in {t}?", "SELECT MIN({cc}) AS [min_{c}] FROM {t_};"),
    ]
    for t in contract["tables"]:
        name = t["table"]
        for c in numeric_cols(t)[:2]:
            for phrase, tpl in agg_phrasings:
                user = phrase.format(c=c, t=name)
                body = tpl.format(c=c, cc=q(c), t_=qt(name))
                sql_ex([t], user, body)

    # 3. Distinct values on low-cardinality-looking text columns.
    for t in contract["tables"]:
        name = t["table"]
        for c in text_cols(t)[:2]:
            user = f"List the distinct {c} values in {name}."
            body = f"SELECT DISTINCT {q(c)} FROM {qt(name)} ORDER BY {q(c)};"
            sql_ex([t], user, body)

    # 4. Null / quarantine / data-quality checks.
    for t in contract["tables"][:8]:
        name = t["table"]
        c = (numeric_cols(t) or text_cols(t) or date_cols(t) or ["_batch_id"])[0]
        user = f"Find rows in {name} where {c} is missing."
        body = (f"SELECT * FROM {qt(name)} WHERE {q(c)} IS NULL;")
        sql_ex([t], user, body)

    # 5. Gold-layer joins, grounded in real keys and measures.
    fact = by_name.get("gold.fact_sales")
    # (dimension, fact key, dimension key, label) — dim_date's key is date_key, not order_date_key.
    dims = [
        ("gold.dim_customer", "customer_key", "customer_key", "customer_name"),
        ("gold.dim_product", "product_key", "product_key", "product_name"),
        ("gold.dim_territory", "territory_key", "territory_key", "territory_name"),
        ("gold.dim_promotion", "promotion_key", "promotion_key", "promotion_name"),
        ("gold.dim_date", "order_date_key", "date_key", "year_month"),
    ]
    if fact and all(d[0] in by_name for d in dims):
        fact_keys = ["line_total", "discount"] + [fk for _, fk, _, _ in dims]
        for dim, fkey, dkey, label in dims:
            user = f"What are total sales by {label.replace('_', ' ')}?"
            body = (f"SELECT d.{q(label)}, SUM(f.{q('line_total')}) AS [total_sales]\n"
                    f"FROM {qt('gold.fact_sales')} AS f\n"
                    f"JOIN {qt(dim)} AS d ON f.{q(fkey)} = d.{q(dkey)}\n"
                    f"GROUP BY d.{q(label)}\n"
                    f"ORDER BY [total_sales] DESC;")
            sql_ex([reduced(fact, fact_keys), reduced(by_name[dim], [dkey, label])],
                   user, body)

        user = "Show monthly sales for 2024."
        body = (f"SELECT d.{q('year_month')}, SUM(f.{q('line_total')}) AS [total_sales]\n"
                f"FROM {qt('gold.fact_sales')} AS f\n"
                f"JOIN {qt('gold.dim_date')} AS d ON f.{q('order_date_key')} = d.{q('date_key')}\n"
                f"WHERE d.{q('year')} = 2024\n"
                f"GROUP BY d.{q('year_month')}\n"
                f"ORDER BY d.{q('year_month')};")
        sql_ex([reduced(fact, ["order_date_key", "line_total"]),
                reduced(by_name["gold.dim_date"], ["date_key", "year", "year_month"])],
               user, body)

        user = "Which 10 products generated the most revenue?"
        body = (f"SELECT TOP 10 d.{q('product_name')}, SUM(f.{q('line_total')}) AS [revenue]\n"
                f"FROM {qt('gold.fact_sales')} AS f\n"
                f"JOIN {qt('gold.dim_product')} AS d ON f.{q('product_key')} = d.{q('product_key')}\n"
                f"GROUP BY d.{q('product_name')}\n"
                f"ORDER BY [revenue] DESC;")
        sql_ex([reduced(fact, ["product_key", "line_total"]),
                reduced(by_name["gold.dim_product"], ["product_key", "product_name"])],
               user, body)

        user = "What is the average discount per promotion type?"
        body = (f"SELECT d.{q('promotion_type')}, AVG(f.{q('discount')}) AS [avg_discount]\n"
                f"FROM {qt('gold.fact_sales')} AS f\n"
                f"JOIN {qt('gold.dim_promotion')} AS d ON f.{q('promotion_key')} = d.{q('promotion_key')}\n"
                f"GROUP BY d.{q('promotion_type')};")
        sql_ex([reduced(fact, ["promotion_key", "discount"]),
                reduced(by_name["gold.dim_promotion"], ["promotion_key", "promotion_type"])],
               user, body)

    # 6. Silver-layer special tables.
    quar = by_name.get("silver._quarantine")
    if quar:
        user = "Which rows failed silver validation rules?"
        body = (f"SELECT [source_table], [business_key], [failed_rules], [quarantined_at] "
                f"FROM {qt('silver._quarantine')} ORDER BY [quarantined_at] DESC;")
        sql_ex([quar], user, body)

    cfg = by_name.get("bronze._load_config")
    if cfg:
        user = "Which bronze load configurations are currently active?"
        body = (f"SELECT [source_table], [target_table], [watermark_column], [last_watermark] "
                f"FROM {qt('bronze._load_config')} WHERE [is_active] = 1;")
        sql_ex([cfg], user, body)

    log = by_name.get("bronze._run_log")
    if log:
        user = "Show failed batch runs from the last 100 records."
        body = (f"SELECT TOP 100 [batch_id], [target_table], [status], [error], [started_at] "
                f"FROM {qt('bronze._run_log')} WHERE [status] <> 'success' ORDER BY [started_at] DESC;")
        sql_ex([log], user, body)

    # 7. fab CLI schema/listing commands (still schema-only, no row data).
    base = contract["source"]
    item = base.rstrip("/")
    choices = [
        ("List the tables in the retail lakehouse.", f"fab ls {item}/Tables"),
        ("List the schemas in the retail lakehouse.", f"fab ls {item}/Tables"),
        ("Show the schema of the gold fact sales table.",
         f"fab table schema {item}/Tables/gold/fact_sales --json"),
        ("Show the schema of the silver customer table.",
         f"fab table schema {item}/Tables/silver/customer --json"),
        ("Show the schema of the bronze load config table.",
         f"fab table schema {item}/Tables/bronze/_load_config --json"),
        ("What CLI lists the warehouse items in the workspace?", f"fab ls {base.split('/')[0]}"),
        ("How do I inspect the product table schema?",
         f"fab table schema {item}/Tables/silver/product --json"),
        ("How do I list lakehouse tables as JSON?",
         f"fab ls {item}/Tables --json"),
    ]
    cli_schema = f"- {item}"
    for user, cmd in choices:
        add(CLI_SYSTEM.format(schema=cli_schema), user, f"```bash\n{cmd}\n```")

    return examples


def task_of(ex):
    s = ex["system"]
    return ("router" if s.startswith("You route") else "doc" if "EXCERPT" in s
            else "dax" if "DAX assistant" in s else "cli" if "fab" in ex["assistant"][:12] else "sql")


def bad_identifiers(ex):
    """Bracketed names in a SQL answer that are not tables/columns in its own prompt."""
    if not ex["assistant"].startswith("```sql"):
        return []
    sql = ex["assistant"]
    cols = {}  # "schema.table" -> its columns
    for m in re.finditer(r"^- (\w+\.\w+)\((.*)\)$", ex["system"], re.M):
        cols[m[1]] = {c.split(":")[0].strip() for c in m[2].split(",")}
    # Columns must come from the tables the query actually reads, not just any table in the prompt.
    used_tables = {f"{s}.{t}" for s, t in re.findall(r"\[(\w+)\]\.\[(\w+)\]", sql)} & cols.keys()
    allowed = set().union(*(cols[t] for t in used_tables or cols)) | {p for t in cols for p in t.split(".")}
    aliases = set(re.findall(r"AS \[([^\]]+)\]", sql))
    bad = set(re.findall(r"\[([^\]]+)\]", sql)) - allowed - aliases
    # An alias-qualified column must belong to that alias's table, e.g. d.[x] with d = gold.dim_date.
    alias_of = {a: f"{s}.{t}" for s, t, a in re.findall(r"\[(\w+)\]\.\[(\w+)\] AS (\w+)\b", sql)}
    for a, c in re.findall(r"\b(\w+)\.\[([^\]]+)\]", sql):
        if a in alias_of and c not in cols.get(alias_of[a], ()):
            bad.add(f"{a}.{c}")
    return sorted(bad)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contract", default=str(ROOT.parent / "fabric-airgap" / "contract.json"))
    ap.add_argument("--outdir", default=str(ROOT / "data"))
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--eval-frac", type=float, default=0.08)
    ap.add_argument("--requests", default=str(ROOT / "data" / "skill_requests.json"))
    ap.add_argument("--tokenizer", default="Qwen/Qwen2.5-3B-Instruct")
    ap.add_argument("--max-len", type=int, default=512, help="must match train_qlora.py --max-len")
    args = ap.parse_args()

    contract = json.loads(Path(args.contract).read_text())
    rng = random.Random(args.seed)
    examples = build(contract, rng)
    skills = load_skills()
    examples += build_router(skills, json.loads(Path(args.requests).read_text()), rng)
    examples += build_docs(skills, rng)
    examples += build_dax(contract)
    bad = [(e["user"], b) for e in examples if (b := bad_identifiers(e) + bad_dax(e))]
    if bad:
        raise SystemExit(f"{len(bad)} examples use columns missing from their prompt, e.g. {bad[:3]}")

    # Deterministic split so eval never leaks into training on reruns.
    def bucket(ex):
        digest = hashlib.sha256(
            (ex["user"] + ex["assistant"]).encode("utf-8")).hexdigest()
        return int(digest[:8], 16) / 0xffffffff

    # Drop examples longer than the training window, so no answer is ever truncated.
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(args.tokenizer)

    def n_tokens(ex):
        msgs = [{"role": "system", "content": ex["system"]}, {"role": "user", "content": ex["user"]},
                {"role": "assistant", "content": ex["assistant"]}]
        return len(tok.apply_chat_template(msgs, tokenize=True))
    before = len(examples)
    examples = [e for e in examples if n_tokens(e) <= args.max_len]
    print(f"dropped {before - len(examples)} examples over {args.max_len} tokens")

    forced = [e for e in examples if e.get("split") == "eval"]  # held-out skills
    examples = [e for e in examples if e.get("split") != "eval"]
    train = [e for e in examples if bucket(e) >= args.eval_frac]
    eval_ = [e for e in examples if bucket(e) < args.eval_frac] + [
        {k: v for k, v in e.items() if k != "split"} for e in forced]
    rng.shuffle(train)
    rng.shuffle(eval_)

    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("train.jsonl", train), ("eval.jsonl", eval_)):
        path = out / name
        with path.open("w") as f:
            for ex in rows:
                f.write(json.dumps(ex, ensure_ascii=False) + "\n")
        print(f"{path}: {len(rows)} examples")
    for name, rows in (("train", train), ("eval", eval_)):
        kinds = defaultdict(int)
        for e in rows:
            kinds[task_of(e)] += 1
        print(f"{name} kinds:", dict(kinds))


if __name__ == "__main__":
    main()
