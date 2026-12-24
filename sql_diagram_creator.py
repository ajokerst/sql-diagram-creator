#!/usr/bin/env python3
"""Turn T-SQL files into Markdown with a Mermaid diagram and detail tables for every query.

    python sql_diagram_creator.py INPUT OUTPUT [--no-recursive]
    python sql_diagram_creator.py                 opens folder pickers

Needs: pip install sqlglot
"""
from __future__ import annotations

import argparse
import codecs
import re
import sys
from pathlib import Path

try:
    import sqlglot
    from sqlglot import exp
    from sqlglot.dialects.tsql import TSQL
except ImportError:
    sys.exit("The 'sqlglot' package is missing. Install it with:  python -m pip install sqlglot")

__version__ = "1.0.1"


# ---------- Finding the queries in a script ----------
# Scripts and procedures hold much more than queries (IF, WHILE, DECLARE, EXEC ...), and no parser
# reads all of that. So the queries are cut out first, and each one is parsed on its own.

TOKEN = re.compile(r"""
    (?P<comment>--[^\n]*)
  | (?P<open>/\*)
  | (?P<string>N?'(?:''|[^'])*')
  | (?P<name>\[(?:\]\]|[^\]])*\]|"(?:""|[^"])*")
  | (?P<word>[\w@\#$]+)
  | (?P<assign>[-+*/%&|^]=)
  | (?P<not>![<>])
  | (?P<mark>[();,.]|::)
  | (?P<other>\S)
""", re.X | re.I)

GO_REST = re.compile(r"([ \t]+\d+)?[ \t]*;?[ \t\r]*(--[^\n]*)?(?=\n|\Z)")
COMMENT_END = re.compile(r"/\*|\*/")

# Words that begin another statement, so they end the query before them.
STATEMENT_WORDS = set("""
    ALTER BACKUP BEGIN BREAK BULK CLOSE COMMIT CONTINUE CREATE DBCC DEALLOCATE DECLARE DENY DROP EXEC EXECUTE GOTO GRANT
    IF INSERT KILL RESTORE DELETE UPDATE MERGE OPEN PRINT RAISERROR RETURN REVOKE ROLLBACK SAVE SET THROW TRUNCATE USE WAITFOR WHILE
""".split())
# Pairs that do the same: the end of a cursor or view, and statements whose first word can also be a name.
OTHER_ENDS = {("FOR", "UPDATE"), ("FOR", "READ"), ("WITH", "CHECK"), ("ENABLE", "TRIGGER"), ("DISABLE", "TRIGGER")}
MAIN_WORDS = {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE"}


def tokenize(sql: str) -> list[tuple[str, str, int, int]]:
    """(kind, text, start, end) without comments. Words are upper-case. A GO line becomes kind 'go'."""
    tokens, pos = [], 0
    while match := TOKEN.search(sql, pos):
        kind, text, pos = match.lastgroup, match.group(), match.end()
        if kind == "open":  # T-SQL comments can be nested
            depth = 1
            while depth and (mark := COMMENT_END.search(sql, pos)):
                depth += 1 if mark.group() == "/*" else -1
                pos = mark.end()
            if depth:
                break
        elif kind == "word":
            is_go = text.upper() == "GO" and GO_REST.match(sql, pos) and not sql[sql.rfind("\n", 0, match.start()) + 1:match.start()].strip()
            tokens.append(("go" if is_go else "word", text.upper(), match.start(), pos))
        elif kind != "comment":
            tokens.append((kind, text, match.start(), pos))
    return tokens


def starts_cte(tokens: list, i: int) -> bool:
    """WITH name AS (   or   WITH name (columns) AS (   and not a table hint such as WITH (NOLOCK)."""
    if tokens[i][1] != "WITH" or i + 2 >= len(tokens) or tokens[i + 1][0] not in ("word", "name"):
        return False
    j = i + 2
    if tokens[j][1] == "(":
        while j < len(tokens) and tokens[j][1] != ")":
            j += 1
        j += 1
    return j + 1 < len(tokens) and tokens[j][1] == "AS" and tokens[j + 1][1] == "("


def find_queries(sql: str) -> list[str]:
    """Every SELECT in the script with its CTEs, and INSERT ... SELECT, as separate texts."""
    tokens, queries, i = tokenize(sql), [], 0
    while i < len(tokens):
        kind, text, start, _ = tokens[i]
        following = tokens[i + 1][1] if i + 1 < len(tokens) else ""
        cte = kind == "word" and starts_cte(tokens, i)
        permission = text == "SELECT" and following in ("ON", ",", "TO", "(")  # GRANT SELECT ON ...
        if permission and following == "(":
            permission = i > 0 and tokens[i - 1][1] in ("GRANT", "DENY", "REVOKE")
        if not (kind == "word" and (cte or text == "INSERT" or text == "SELECT" and not permission)):
            i += 1
            continue

        main = None if cte else text      # the verb that the statement is about
        needs_select = text == "INSERT"   # INSERT INTO t ... SELECT is one statement
        depth = cases = 0
        first, previous, end, i = i, text, tokens[i][3], i + 1
        while i < len(tokens):
            kind, text, _, token_end = tokens[i]
            if kind == "go" or text == ";" and kind == "mark" and depth == 0:
                break
            if kind == "mark" and text == "(":
                depth += 1
            elif kind == "mark" and text == ")":
                if depth == 0:
                    break
                depth -= 1
            elif kind == "word" and text == "CASE":
                cases += 1
            elif kind == "word" and text in ("END", "ELSE"):
                if not cases:
                    break
                cases -= text == "END"
            elif kind == "word" and depth == 0 and not cases and previous != ".":
                if main is None and text in MAIN_WORDS:
                    main, needs_select = text, text == "INSERT"
                elif text == "SELECT":
                    if not (needs_select or previous in ("UNION", "ALL", "EXCEPT", "INTERSECT")):
                        break
                    needs_select = False
                elif text == "WITH" and starts_cte(tokens, i):
                    break
                elif (text, tokens[i + 1][1] if i + 1 < len(tokens) else "") in OTHER_ENDS:
                    break
                elif text == "FETCH" and previous not in ("ROW", "ROWS"):
                    break
                elif main == "MERGE" or main == "UPDATE" and text == "SET":
                    pass
                elif needs_select and text in ("VALUES", "EXEC", "EXECUTE", "DEFAULT"):
                    needs_select = False  # INSERT without a SELECT, so a SELECT after it is another query
                elif text in STATEMENT_WORDS:
                    break
            previous, end, i = text, token_end, i + 1
        if ("word", "SELECT") in {token[:2] for token in tokens[first:i]}:
            queries.append(sql[start:end])
    return queries


def simplify(query: str) -> str:
    """Rewrites the few pieces of T-SQL that sqlglot does not read. None of them changes what is shown."""
    tokens, changes = tokenize(query), []
    for i, (kind, text, start, end) in enumerate(tokens):
        before = tokens[i - 1] if i else ("", "", 0, 0)
        if kind == "assign":  # @x += 1  is read as  [@x +=] = 1
            if before[1].startswith("@"):
                changes.append((before[2], end, f"[{query[before[2]:before[3]]} {text}] ="))
            else:
                changes.append((start, end, "="))
        elif kind == "not":  # old spelling:  a !> b  means  a <= b
            changes.append((start, end, {"!>": "<=", "!<": ">="}[text]))
        elif text == "::" and before[1] in ("FROM", "JOIN", "APPLY", ","):  # FROM ::fn_name()
            changes.append((start, end, ""))
        elif text == "INSERT":  # INSERT INTO t WITH (TABLOCK) (a, b) SELECT ...
            j = i + 1
            while j < len(tokens) and (tokens[j][0] == "name" or tokens[j][1] in ("INTO", ".") or tokens[j][0] == "word" and tokens[j][1] != "WITH"):
                j += 1
            if j + 1 < len(tokens) and tokens[j][1] == "WITH" and tokens[j + 1][1] == "(":
                close = next((k for k in range(j, len(tokens)) if tokens[k][1] == ")"), None)
                if close:
                    changes.append((tokens[j][2], tokens[close][3], ""))
    for start, end, text in sorted(changes, reverse=True):
        query = query[:start] + text + query[end:]
    return query


def split_cte_change(query: str) -> tuple[str, str] | None:
    """WITH a AS (...) UPDATE ...  ->  the CTEs with a stand-in query, and the rest."""
    depth = 0
    tokens = tokenize(query)
    for kind, text, start, _ in tokens:
        depth += (text == "(") - (text == ")") if kind == "mark" else 0
        if kind == "word" and depth == 0 and text in MAIN_WORDS:
            return (query[:start] + "SELECT 1", query[start:]) if tokens[0][1] == "WITH" and text != "SELECT" else None
    return None


# ---------- Reading one query ----------

class AsWritten(TSQL):
    """T-SQL without sqlglot's function translation, which shows SYSDATETIME() as GETDATE(), for example."""

    class Parser(TSQL.Parser):
        FUNCTIONS = {}
        FUNCTION_PARSERS = {k: v for k, v in TSQL.Parser.FUNCTION_PARSERS.items() if k in ("CAST", "TRY_CAST", "CONVERT", "TRY_CONVERT", "OPENJSON")}
        NO_PAREN_FUNCTIONS = {}

    class Generator(TSQL.Generator):
        TYPE_MAPPING = {**TSQL.Generator.TYPE_MAPPING, exp.DataType.Type.INT: "INT"}


def sql_text(node) -> str:
    return "" if node is None else re.sub(r"\s+", " ", node.sql(dialect=AsWritten, comments=False, normalize_functions=False)).strip()


def arg(node, name: str):
    """sqlglot 28 renamed the 'from' argument to 'from_'."""
    return node.args.get(name) or node.args.get(name + "_")


def split_conditions(node) -> list[str]:
    """The parts of a condition that are joined with AND, or with OR when there is no AND at the top."""
    for kind, word in ((exp.And, "AND"), (exp.Or, "OR")):
        if isinstance(node, kind):
            return [text if i == 0 else f"{word} {text}" for i, text in enumerate(sql_text(p) for p in node.flatten(unnest=False))]
    return [sql_text(node)]


def join_name(join: exp.Join) -> str:
    if isinstance(join.this, exp.Lateral):
        return "CROSS APPLY" if join.this.args.get("cross_apply") else "OUTER APPLY"
    side, kind = (join.side or "").upper(), (join.kind or "").upper()
    if not side and not kind and not join.args.get("on"):
        return "comma"
    if side:
        return f"{side} JOIN"
    return f"{kind} JOIN" if kind in ("CROSS", "FULL") else "INNER JOIN"


class Source:
    """A table, view, CTE, subquery or function that a query reads from."""

    def __init__(self, node, number: int, ctes: set[str]):
        inner = node.this if isinstance(node, exp.Lateral) else node
        self.id = f"t{number}"
        self.alias = node.alias or ""
        self.is_cte = False
        if isinstance(inner, exp.Table) and not isinstance(inner.this, exp.Func):
            self.name = ".".join(part.name for part in inner.parts)
            self.is_cte = len(inner.parts) == 1 and self.name.lower() in ctes
        elif isinstance(inner, (exp.Subquery, exp.Values)):
            self.name = "VALUES list" if inner.find(exp.Values) and not inner.find(exp.Select) else "subquery"
        else:
            plain = inner.copy()
            plain.set("alias", None)
            self.name = sql_text(plain)
        self.known_as = {(self.alias or self.name.split(".")[-1]).lower()}
        if not self.alias:
            self.known_as.add(self.name.lower())

    @property
    def label(self) -> str:
        name = f"{self.name} (CTE)" if self.is_cte else self.name
        return name if not self.alias or self.alias.lower() == self.name.lower() else f"{name} AS {self.alias}"


def describe_select(select: exp.Select, ctes: set[str]) -> dict:
    sources: list[Source] = []

    def add(node) -> Source:
        sources.append(Source(node, len(sources) + 1, ctes))
        return sources[-1]

    from_ = arg(select, "from")
    if from_ is not None:
        add(from_.this)
    joins = []
    # Joins inside brackets, FROM a JOIN (b JOIN c ON ...) ON ..., belong to the table before them.
    nested = list(from_.this.args.get("joins") or []) if from_ is not None and isinstance(from_.this, exp.Table) else []
    for join in nested + list(select.args.get("joins") or []):
        for inner in [join] + (list(join.this.args.get("joins") or []) if isinstance(join.this, exp.Table) else []):
            before = list(sources)
            right = add(inner.this)
            on = inner.args.get("on")
            using = [sql_text(u) for u in inner.args.get("using") or []]
            mentioned = {c.table.lower() for c in (on or inner.this).find_all(exp.Column) if c.table}
            left = [s for s in before if s.known_as & mentioned]
            joins.append({"type": join_name(inner), "left": left or before[-1:], "right": right,
                          "on": on, "text": sql_text(on) if on is not None else ("USING " + ", ".join(using) if using else "")})

    order = select.args.get("order")
    limit, offset = select.args.get("limit"), select.args.get("offset")
    rows = []
    if limit is not None:
        amount = sql_text(limit.args.get("expression") or limit.args.get("count"))
        options = limit.args.get("limit_options") or limit
        rows.append(f"TOP {amount}" if isinstance(limit, exp.Limit) else f"FETCH {amount} ROWS")
        if options.args.get("percent"):
            rows[-1] += " PERCENT"
        if options.args.get("with_ties"):
            rows[-1] += " WITH TIES"
    if offset is not None and sql_text(offset.expression) != "0":
        rows.append(f"OFFSET {sql_text(offset.expression)} ROWS")

    columns = []
    for item in select.expressions:
        # T-SQL also allows  name = expression
        if isinstance(item, exp.EQ) and isinstance(item.this, (exp.Column, exp.Literal)):
            columns.append((sql_text(item.expression), item.this.name))
        else:
            columns.append((sql_text(item.this), item.alias) if isinstance(item, exp.Alias) else (sql_text(item), ""))
    group = select.args.get("group")
    conditions = {k: split_conditions(select.args[k].this) if select.args.get(k) else [] for k in ("where", "having")}
    into = select.args.get("into")
    return {
        "sources": sources, "joins": joins, "columns": columns, "distinct": bool(select.args.get("distinct")),
        "group_by": [sql_text(e) for e in group.expressions] or [re.sub(r"(?i)^GROUP BY\s*", "", sql_text(group))] if group else [],
        "where": conditions["where"], "having": conditions["having"], "rows": rows, "into": sql_text(into.this) if into else "",
        "order_by": [(sql_text(o.this), "DESC" if o.args.get("desc") else "ASC") for o in order.expressions] if order else [],
    }


def select_title(select: exp.Select) -> str:
    """What this SELECT is: a CTE, a subquery, part of a UNION, the source of an INSERT, or the query itself."""
    node, part = select, ""
    while node.parent is not None:
        parent = node.parent
        if isinstance(parent, exp.SetOperation) and node.arg_key in ("this", "expression"):
            part = f" ({parent.key.upper()} part)"
        elif isinstance(parent, exp.CTE):
            return f"CTE {parent.alias}{part}"
        elif isinstance(parent, exp.Insert):
            target = parent.this.this if isinstance(parent.this, exp.Schema) else parent.this
            return f"INSERT INTO {sql_text(target)}{part}"
        elif isinstance(parent, exp.Lateral):
            return f"Subquery {parent.alias}{part}".rstrip()
        elif isinstance(parent, exp.Subquery):
            if parent.alias or isinstance(parent.parent, (exp.From, exp.Join)):
                return f"Subquery {parent.alias}{part}".rstrip()
        elif not isinstance(parent, exp.With):
            for clause, word in ((exp.Where, "WHERE"), (exp.Having, "HAVING"), (exp.Join, "ON")):
                if select.find_ancestor(clause, exp.Select) and isinstance(select.find_ancestor(clause, exp.Select), clause):
                    return f"Subquery in {word}{part}"
            return f"Subquery{part}"
        node = parent
    return f"Query{part}"


# ---------- Writing Markdown ----------

def mermaid_text(text: str, limit: int = 90) -> str:
    """Text for a quoted Mermaid label. Special characters become Mermaid's #name; codes."""
    text = re.sub(r"\s+", " ", text)
    if len(text) > limit:
        text = text[:limit - 3] + "..."
    codes = {"#": "#35;", '"': "#quot;", "<": "#lt;", ">": "#gt;", "&": "#amp;", "`": "#96;", "\\": "#92;", "*": "#42;", "_": "#95;", "|": "#124;"}
    return "".join(codes.get(ch, ch) for ch in text)


def mermaid(info: dict) -> str:
    lines = ["```mermaid", "flowchart LR"]
    for s in info["sources"]:
        left, right = ('(["', '"])') if s.is_cte or s.name == "subquery" else ('["', '"]')
        lines.append(f"  {s.id}{left}{mermaid_text(s.label)}{right}")
    for join in info["joins"]:
        label = mermaid_text(join["type"]) + (f"<br/>{mermaid_text(join['text'])}" if join["text"] else "")
        for i, source in enumerate(join["left"]):  # a condition can use several earlier tables
            arrow = "-.-" if join["type"] == "comma" else "---"
            lines.append(f'  {source.id} {arrow}|"{label if i == 0 else mermaid_text(join["type"])}"| {join["right"].id}')
    return "\n".join(lines + ["```", ""])


def code(text: str) -> str:
    """Inline code that is safe in a table cell, also when it holds backticks or pipes."""
    fence = "`" * (max((len(m) for m in re.findall("`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}".replace("|", "\\|")


def table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows]) + "\n"


def details(info: dict) -> str:
    parts = []
    if info["into"]:
        parts.append(f"Writes to {code(info['into'])}\n")
    if any(name for _, name in info["columns"]):
        rows = [[code(e), code(name) if name else ""] for e, name in info["columns"]]
        parts.append(table(["SELECT DISTINCT" if info["distinct"] else "SELECT", "Name"], rows))
    else:
        parts.append(table(["SELECT DISTINCT" if info["distinct"] else "SELECT"], [[code(e)] for e, _ in info["columns"]]))
    if info["joins"]:
        parts.append(table(["JOIN", "Table", "Condition"],
                           [[j["type"], code(j["right"].label), code(j["text"]) if j["text"] else ""] for j in info["joins"]]))
    for key, title in (("where", "WHERE"), ("group_by", "GROUP BY"), ("having", "HAVING")):
        if info[key]:
            parts.append(table([title], [[code(t)] for t in info[key]]))
    if info["order_by"]:
        parts.append(table(["ORDER BY", "Direction"], [[code(e), d] for e, d in info["order_by"]]))
    if info["rows"]:
        parts.append(table(["Rows"], [[code(t)] for t in info["rows"]]))
    return "\n".join(parts)


def build_markdown(sql: str, title: str = "SQL diagram") -> tuple[str, list[str]]:
    """The Markdown text and a list of queries that could not be read."""
    out, problems, number, empty = [f"# {title}", ""], [], 0, 0
    queries = find_queries(sql)
    for query in queries:  # the list can grow
        first_line = re.sub(r"\s+", " ", query)[:80]
        try:
            tree = sqlglot.parse_one(simplify(query), read=AsWritten)
        except Exception as error:  # sqlglot raises several kinds
            if parts := split_cte_change(query):  # at least show the CTEs, and subqueries in the rest
                at = queries.index(query) + 1
                queries[at:at] = [parts[0]] + find_queries(parts[1])
                continue
            message = re.sub(r"\x1b\[[0-9;]*m|\s+", lambda m: " " if m.group().isspace() else "", str(error)).split(". Line")[0]
            problems.append(f"{first_line} ... ({message.strip()[:200]})")
            continue
        if isinstance(tree, exp.Command) or not tree.find(exp.Select):
            problems.append(f"{first_line} ... (not understood)")
            continue
        ctes = {c.alias.lower() for c in tree.find_all(exp.CTE)}
        selects = list(tree.find_all(exp.Select, bfs=False))
        for select in sorted(selects, key=lambda s: s.find_ancestor(exp.CTE) is None):  # CTEs first, as they are written
            info = describe_select(select, ctes)
            if not info["sources"]:  # SELECT 1, SELECT @x = 5
                empty += 1
                continue
            number += 1
            out += [f"## {number}. {select_title(select)}", "", mermaid(info), details(info)]
    if not number:
        out += ["No queries that read from a table were found.", ""]
    if empty:
        out += [f"Not shown: {empty} SELECT without a table." if empty == 1 else f"Not shown: {empty} SELECTs without a table.", ""]
    if problems:
        out += ["## Not read", "", "These queries could not be parsed:", ""] + [f"- {code(p)}" for p in problems] + [""]
    return "\n".join(out), problems


# ---------- Files ----------

def read_sql(path: Path) -> str:
    data = path.read_bytes()
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):  # SSMS can save "Unicode" files
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def process_folder(source: Path, target: Path, recursive: bool = True) -> tuple[int, int, list[str]]:
    """Returns the number of .sql files, the number of files written and the problems."""
    files = sorted(p for p in (source.rglob("*") if recursive else source.glob("*")) if p.is_file() and p.suffix.lower() == ".sql")
    written, problems = 0, []
    for path in files:
        relative = path.relative_to(source)
        try:
            text, unread = build_markdown(read_sql(path), path.name)
            output = target / relative.parent / f"{path.stem}_diagram.md"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(text, encoding="utf-8", newline="\n")
            written += 1
            problems += [f"{relative}: {p}" for p in unread]
        except (OSError, RecursionError) as error:
            problems.append(f"{relative}: {error}")
    return len(files), written, problems


def run_window() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    root.withdraw()
    source = filedialog.askdirectory(title="Folder with the .sql files")
    target = source and filedialog.askdirectory(title="Folder for the Markdown files")
    if not target:
        return 0
    total, written, problems = process_folder(Path(source), Path(target))
    if not total:
        messagebox.showinfo("SQL Diagram Creator", "No .sql files found.")
    elif problems:
        log = Path(target) / "sql_diagram_problems.log"
        log.write_text("\n".join(problems) + "\n", encoding="utf-8")
        messagebox.showwarning("SQL Diagram Creator", f"Wrote {written} of {total} files.\n{len(problems)} problem(s), listed in:\n{log}")
    else:
        messagebox.showinfo("SQL Diagram Creator", f"Wrote {written} file(s) to:\n{target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turn T-SQL files into Markdown with Mermaid diagrams. Without folders it opens folder pickers.")
    parser.add_argument("input", nargs="?", type=Path, help="folder with .sql files, or one .sql file")
    parser.add_argument("output", nargs="?", type=Path, help="folder for the Markdown files")
    parser.add_argument("--no-recursive", action="store_true", help="skip subfolders")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    if args.input is None:
        return run_window()
    if args.output is None:
        parser.error("give an output folder too")
    if args.input.is_file():
        text, problems = build_markdown(read_sql(args.input), args.input.name)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / f"{args.input.stem}_diagram.md").write_text(text, encoding="utf-8", newline="\n")
        total = written = 1
    elif args.input.is_dir():
        total, written, problems = process_folder(args.input, args.output, not args.no_recursive)
    else:
        parser.error(f"not found: {args.input}")
    print(f"Wrote {written} of {total} file(s) to {args.output}")
    for problem in problems:
        print(f"  Problem: {problem}", file=sys.stderr)
    return 2 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
