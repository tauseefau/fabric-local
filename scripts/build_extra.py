"""Extra training tasks: skill routing, answering from skill docs, and DAX.

Each builder returns {system, user, assistant[, split]} records. split="eval"
forces a record into the eval set (used for held-out skills, so the eval
measures whether the model can read a skill it has never been trained on).
"""
import re

from skills import code_blocks, doc_prompt, router_prompt, sections

# Never shown in training: stand-ins for skills that get added or rewritten later.
HOLDOUT_SKILLS = {"activator-cli", "variable-library-cli", "eventschemaset-cli"}


def build_router(skills, requests, rng, n_candidates=5):
    by_name = {s["name"]: s for s in skills}
    train_pool = [s for s in skills if s["name"] not in HOLDOUT_SKILLS]
    out = []
    for name, asks in requests.items():
        if name not in by_name:
            continue  # skill removed upstream; its requests are simply skipped
        held = name in HOLDOUT_SKILLS
        others = [s for s in (skills if held else train_pool) if s["name"] != name]
        for ask in asks:
            cands = rng.sample(others, n_candidates - 1) + [by_name[name]]
            rng.shuffle(cands)
            out.append({"system": router_prompt(cands), "user": ask, "assistant": name,
                        **({"split": "eval"} if held else {})})
            if not held and rng.random() < 0.35:  # correct skill absent -> must say none
                cands = rng.sample(others, n_candidates)
                out.append({"system": router_prompt(cands), "user": ask, "assistant": "none"})
    return out


DOC_QUESTIONS = ["How do I {h}?", "Show me the {lang} for: {h}", "Give me the command for {h}."]


def build_docs(skills, rng, per_skill=8, max_code_words=45, max_words=120):
    pool = []
    for s in skills:
        for heading, text in sections(s, max_words=max_words):
            blocks = code_blocks(text)
            if blocks and len(blocks[0][1].split()) <= max_code_words and len(heading) > 3:
                pool.append((s, heading, text, blocks[0]))
    out = []
    by_skill = {}
    for item in pool:
        by_skill.setdefault(item[0]["name"], []).append(item)
    for name, items in by_skill.items():
        held = name in HOLDOUT_SKILLS
        for s, heading, text, (lang, code) in rng.sample(items, min(per_skill, len(items))):
            h = heading[0].lower() + heading[1:] if heading[1:2].islower() else heading
            user = rng.choice(DOC_QUESTIONS).format(h=h, lang=lang)
            rec = {"system": doc_prompt(name, text), "user": user,
                   "assistant": f"```{lang}\n{code}\n```"}
            out.append({**rec, "split": "eval"} if held else rec)
            if not held and rng.random() < 0.2:  # wrong excerpt -> must refuse, not invent
                other = rng.choice([p for p in pool if p[0]["name"] not in HOLDOUT_SKILLS | {name}])
                out.append({"system": doc_prompt(other[0]["name"], other[2]),
                            "user": user, "assistant": "not in excerpt"})
    return out


DAX_SYSTEM = """You are a Power BI DAX assistant for a star-schema semantic model.
Write exactly one DAX measure, or one DAX query when the user asks to show or list results.
Rules: refer to columns as 'table'[column] and to measures as [Measure]; use VAR with _-prefixed names for multi-step logic; use DIVIDE for division; use REMOVEFILTERS to remove filters. 'dim_date' is marked as the date table.
Return only a fenced dax code block.

TABLES
{tables}
MEASURES
{measures}"""

BASE = [("Total Sales", "line_total", "sales"), ("Total Quantity", "quantity", "quantity"),
        ("Total Cost", "standard_cost_amount", "cost")]
DIMS = [("dim_customer", "customer_name", "customer"), ("dim_product", "product_name", "product"),
        ("dim_product", "category", "product category"), ("dim_territory", "territory_name", "territory"),
        ("dim_territory", "country", "country"), ("dim_promotion", "promotion_name", "promotion")]
FILTERS = [("fact_sales", "sales_channel", ["Online", "Reseller"]),
           ("dim_territory", "country", ["Australia", "Canada", "United States"]),
           ("dim_product", "category", ["Bikes", "Accessories"])]
ALL_MEASURES = [m for m, _, _ in BASE] + ["Customer Count", "Order Count"]


def build_dax(contract):
    by_name = {t["table"].split(".", 1)[1]: t for t in contract["tables"] if t["table"].startswith("gold.")}
    out = []

    def add(user, dax, tables, measures):
        lines = []
        for tname, cols in tables.items():
            t = by_name[tname]
            keep = [c for c in t["columns"] if c["name"] in cols]
            lines.append(f"- {tname}(" + ", ".join(f"{c['name']}: {c['type']}" for c in keep) + ")")
        out.append({"system": DAX_SYSTEM.format(tables="\n".join(lines),
                                                measures="\n".join(f"- [{m}]" for m in measures) or "(none)"),
                    "user": user, "assistant": f"```dax\n{dax}\n```"})

    def others(*exclude):
        return [m for m in ALL_MEASURES if m not in exclude]

    for m, col, word in BASE:
        for u in (f"Create a measure for total {word}.", f"Write DAX that sums {col}.", f"I need a {m} measure."):
            add(u, f"{m} = SUM('fact_sales'[{col}])", {"fact_sales": [col]}, others(m))
        for u in (f"Create a measure for average {word} per sales line.", f"Write the average of {col} in DAX."):
            add(u, f"Average {word.title()} = AVERAGE('fact_sales'[{col}])", {"fact_sales": [col]}, others())
    for m, col, phr in (("Customer Count", "customer_key", ["How many distinct customers bought?", "Create a customer count measure."]),
                        ("Order Count", "salesordernumber", ["Count the number of orders.", "Create an order count measure."])):
        for u in phr:
            add(u, f"{m} = DISTINCTCOUNT('fact_sales'[{col}])", {"fact_sales": [col]}, others(m))

    date_tables = {"dim_date": ["date_key", "date", "year", "month_name"], "fact_sales": ["order_date_key"]}
    for m, _, word in BASE:
        for fn, period in (("TOTALYTD", "YTD"), ("TOTALQTD", "QTD"), ("TOTALMTD", "MTD")):
            long = {"YTD": "year to date", "QTD": "quarter to date", "MTD": "month to date"}[period]
            for u in (f"Create a {long} {word} measure.", f"Write {m} {period} in DAX."):
                add(u, f"{m} {period} = {fn}([{m}], 'dim_date'[date])", date_tables, ALL_MEASURES)
        py = f"CALCULATE([{m}], SAMEPERIODLASTYEAR('dim_date'[date]))"
        for u in (f"Show {word} for the same period last year.", f"Create a prior year {word} measure."):
            add(u, f"{m} PY = {py}", date_tables, ALL_MEASURES)
        yoy = (f"{m} YoY % =\nVAR _current = [{m}]\nVAR _prior = {py}\n"
               f"RETURN DIVIDE(_current - _prior, _prior)")
        for u in (f"Calculate year over year growth % for {word}.", f"Write a YoY % measure for {m}.", f"How much did {word} grow versus last year, as a percent?"):
            add(u, yoy, date_tables, ALL_MEASURES)
        run = (f"{m} Running Total =\nVAR _maxDate = MAX('dim_date'[date])\n"
               f"RETURN CALCULATE([{m}], 'dim_date'[date] <= _maxDate, REMOVEFILTERS('dim_date'))")
        for u in (f"Create a running total of {word}.", f"Write a cumulative {word} measure over dates."):
            add(u, run, date_tables, ALL_MEASURES)

        for dim, col, label in DIMS:
            tables = {dim: [col], "fact_sales": [f"{dim.split('_', 1)[1]}_key"]}
            pct = f"{m} % of All {label.title()} = DIVIDE([{m}], CALCULATE([{m}], REMOVEFILTERS('{dim}')))"
            for u in (f"What share of total {word} does each {label} have?", f"Create a percent of total {word} by {label} measure."):
                add(u, pct, tables, ALL_MEASURES)
            rank = f"{label.title()} Rank by {word.title()} = RANKX(ALL('{dim}'[{col}]), [{m}])"
            for u in (f"Rank each {label} by {word}.", f"Create a {label} ranking measure based on {word}."):
                add(u, rank, tables, ALL_MEASURES)
            query = (f"EVALUATE\nSUMMARIZECOLUMNS(\n    '{dim}'[{col}],\n    \"{m}\", [{m}]\n)\n"
                     f"ORDER BY [{m}] DESC")
            for u in (f"Show {word} by {label}.", f"List {m} for each {label}."):
                add(u, query, tables, ALL_MEASURES)
            top = (f"EVALUATE\nTOPN(\n    10,\n    SUMMARIZECOLUMNS('{dim}'[{col}], \"{m}\", [{m}]),\n    [{m}], DESC\n)\n"
                   f"ORDER BY [{m}] DESC")
            add(f"Show the top 10 {label}s by {word}.", top, tables, ALL_MEASURES)

        for tname, col, values in FILTERS:
            tables = {tname: [col]}
            for v in values:
                add(f"Create a measure for {word} in {v} only.",
                    f"{m} {v} = CALCULATE([{m}], '{tname}'[{col}] = \"{v}\")", tables, ALL_MEASURES)

    margin_m = ["Total Sales", "Total Cost", "Customer Count", "Order Count"]
    for u in ("Create a gross margin measure.", "Write sales minus cost in DAX."):
        add(u, "Gross Margin = [Total Sales] - [Total Cost]", {"fact_sales": ["line_total"]}, margin_m)
    for u in ("Create a gross margin % measure.", "What percent of sales is margin?"):
        add(u, "Gross Margin % =\nVAR _sales = [Total Sales]\nRETURN DIVIDE(_sales - [Total Cost], _sales)",
            {"fact_sales": ["line_total"]}, margin_m)
    for u in ("Create average sales per customer.", "How much does each customer spend on average?"):
        add(u, "Sales per Customer = DIVIDE([Total Sales], [Customer Count])", {"fact_sales": ["customer_key"]}, margin_m)
    for u in ("Create average order value.", "Write an average order value measure."):
        add(u, "Average Order Value = DIVIDE([Total Sales], [Order Count])", {"fact_sales": ["salesordernumber"]}, margin_m)
    return out


def bad_dax(ex):
    """Column and measure references in a DAX answer that its prompt does not define."""
    if not ex["system"].startswith("You are a Power BI DAX assistant"):
        return []
    dax = ex["assistant"]
    tables = {m[1]: {c.split(":")[0].strip() for c in m[2].split(",")}
              for m in re.finditer(r"^- (\w+)\((.*)\)$", ex["system"], re.M)}
    measures = set(re.findall(r"^- \[(.+)\]$", ex["system"], re.M))
    bad = [f"'{t}'[{c}]" for t, c in re.findall(r"'(\w+)'\[([^\]]+)\]", dax) if c not in tables.get(t, ())]
    bad += [f"'{t}'" for t in re.findall(r"'(\w+)'(?!\[)", dax) if t not in tables]
    rest = re.sub(r"'\w+'\[[^\]]+\]", "", dax)
    defined = set(re.findall(r"^([^\n=]+?) =", dax, re.M)) | set(re.findall(r'"([^"]+)", \[', dax))
    bad += [f"[{m}]" for m in re.findall(r"\[([^\]]+)\]", rest) if m not in measures | defined]
    return bad
