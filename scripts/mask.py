"""Mask schema names before text goes to a model outside this PC, and put them back in the reply.

Tables become T<n>, column names C<n> (one token per distinct name, so Sales[ProductKey] and Product[ProductKey]
share it), measures M<n>, numbered in schema order. Masking is plain code: the model is never trusted with it.
This masks names only; data values (filter values, query rows) must be kept out of the text by the caller.
"""
import re

ROLES = {"dateTime": "date", "date": "date", "int64": "number", "decimal": "number", "double": "number",
         "string": "category", "boolean": "yes/no"}
TOKEN = re.compile(r"(?<![\w])([TCM])(\d+)(?![\w])")


class Masker:
    def __init__(self, sch):
        self.tables = {t["table"]: f"T{i}" for i, t in enumerate(sch["tables"], 1)}
        self.columns, self.roles = {}, {}
        for t in sch["tables"]:
            for c in t["columns"]:
                self.columns.setdefault(c["name"], f"C{len(self.columns) + 1}")
                self.roles[(t["table"], c["name"])] = ROLES.get(c["type"], c["type"])
        self.measures = {m["name"]: f"M{i}" for i, m in enumerate(sch["measures"], 1)}
        self.back = {tok: name for d in (self.tables, self.columns, self.measures) for name, tok in d.items()}
        # inside [...] a name is a measure or column; elsewhere (bare, or in 'quotes') a table, measure or column.
        # [...] must not contain [ or ]: a JSON list "[" would otherwise swallow the names inside it.
        # shortcut: a name with '' or ]] escaping inside DAX is not masked; fine for Desktop-made names, revisit if seen.
        bare = sorted(set(self.tables) | set(self.measures) | set(self.columns), key=len, reverse=True)
        self._re = re.compile(r"\[([^\[\]]*)\]"
                              + (r"|(?<![\w])(" +"|".join(map(re.escape, bare)) + r")(?![\w])" if bare else ""),
                              re.I)
        self._lower = {n.lower(): n for n in bare}

    def _bare(self, name):
        return self.tables.get(name) or self.measures.get(name) or self.columns.get(name)

    def _sub(self, m):
        if m[1] is not None:  # [name]; other [text] still has the names inside it masked
            tok = self.measures.get(m[1]) or self.columns.get(m[1])
            return f"[{tok}]" if tok else "[" + self.text(m[1]) + "]"
        return self._bare(self._lower[m[2].lower()]) or m[0]

    def text(self, s):
        """Real names -> tokens. Bare words in prose match case-insensitively, so "sales by category" is masked too."""
        return self._re.sub(self._sub, s)

    def unmask(self, s):
        """Tokens -> real names; text that is not a known token is left alone."""
        return TOKEN.sub(lambda m: self.back.get(m[0], m[0]), s)

    def mapping(self):
        """(real name, token, role) for every table, column and measure: what the "what left your PC" view shows."""
        rows = [(t, tok, "table") for t, tok in self.tables.items()]
        rows += [(f"{t}[{c}]", f"{self.tables[t]}[{self.columns[c]}]", role) for (t, c), role in self.roles.items()]
        rows += [(f"[{m}]", f"[{tok}]", "measure") for m, tok in self.measures.items()]
        return rows

    def schema_text(self):
        """The masked schema a remote model sees: tokens and roles, no names, no formulas."""
        return "\n".join(f"{tok}: {role}" for _, tok, role in self.mapping() if role != "table")
