"""Run:  python -m unittest discover -s tests -t ."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import sql_diagram_creator as sdc


def infos(sql):
    """title -> description of every SELECT with a table"""
    result = {}
    for query in sdc.find_queries(sql):
        tree = sdc.sqlglot.parse_one(sdc.simplify(query), read=sdc.AsWritten)
        ctes = {c.alias.lower() for c in tree.find_all(sdc.exp.CTE)}
        for select in tree.find_all(sdc.exp.Select):
            info = sdc.describe_select(select, ctes)
            if info["sources"]:
                result[sdc.select_title(select)] = info
    return result


def edges(info):
    return [(j["type"], [s.label for s in j["left"]], j["right"].label, j["text"]) for j in info["joins"]]


class FindQueries(unittest.TestCase):
    def check(self, sql, *expected):
        self.assertEqual([" ".join(q.split()) for q in sdc.find_queries(sql)], list(expected))

    def test_cte_stays_in_one_piece(self):
        self.check("CREATE PROC p AS\nWITH a AS (\nSELECT 1 x FROM t\n), b (y) AS (SELECT x FROM a)\nSELECT * FROM b\nEND",
                   "WITH a AS ( SELECT 1 x FROM t ), b (y) AS (SELECT x FROM a) SELECT * FROM b")

    def test_statements_without_semicolons(self):
        self.check("SELECT a FROM t\nSELECT b FROM u\nSET @x = 1\nSELECT c FROM v\nEXEC p\nIF @x = 1 SELECT d FROM w ELSE SELECT e FROM z",
                   "SELECT a FROM t", "SELECT b FROM u", "SELECT c FROM v", "SELECT d FROM w", "SELECT e FROM z")

    def test_cursor_and_view_endings(self):
        for ending in ("FOR UPDATE OF a", "FOR UPDATE", "FOR READ ONLY", "WITH CHECK OPTION"):
            self.check(f"DECLARE c CURSOR FOR\nSELECT a FROM t WHERE a > 0\n{ending}\nOPEN c", "SELECT a FROM t WHERE a > 0")
        self.check("SELECT a FROM t WITH (NOLOCK) FOR XML PATH('')", "SELECT a FROM t WITH (NOLOCK) FOR XML PATH('')")

    def test_more_statements_without_semicolons(self):
        for text in ("KILL 55", "BACKUP DATABASE d TO DISK = 'x'", "RESTORE DATABASE d FROM DISK = 'x'",
                     "ENABLE TRIGGER r ON t", "DISABLE TRIGGER r ON t"):
            self.check(f"SELECT a FROM t\n{text}\n", "SELECT a FROM t")
        self.check("SELECT Enable, t.Disable, x AS enable FROM t", "SELECT Enable, t.Disable, x AS enable FROM t")

    def test_set_operations(self):
        self.check("SELECT a FROM t\nUNION ALL\nSELECT b FROM u EXCEPT SELECT c FROM v", "SELECT a FROM t UNION ALL SELECT b FROM u EXCEPT SELECT c FROM v")

    def test_case_and_hints_do_not_end_a_query(self):
        q = "SELECT CASE WHEN a = 1 THEN 2 ELSE 3 END AS x FROM t WITH (NOLOCK) JOIN u WITH (INDEX(i)) ON u.a = t.a OPTION (RECOMPILE)"
        self.check(f"BEGIN {q} END", q)

    def test_offset_fetch_and_cursor(self):
        self.check("SELECT a FROM t ORDER BY a OFFSET 5 ROWS FETCH NEXT 5 ROWS ONLY\nDECLARE c CURSOR FOR SELECT b FROM u OPEN c FETCH NEXT FROM c INTO @b",
                   "SELECT a FROM t ORDER BY a OFFSET 5 ROWS FETCH NEXT 5 ROWS ONLY", "SELECT b FROM u")

    def test_insert_select(self):
        self.check("INSERT INTO t (a) SELECT a FROM u\nINSERT t VALUES (1)\nSELECT b FROM v INSERT t EXEC p\nSELECT c FROM w; WITH c AS (SELECT 1 a FROM x) INSERT INTO t SELECT a FROM c",
                   "INSERT INTO t (a) SELECT a FROM u", "SELECT b FROM v", "SELECT c FROM w", "WITH c AS (SELECT 1 a FROM x) INSERT INTO t SELECT a FROM c")

    def test_subqueries_in_other_statements(self):
        self.check("IF EXISTS (SELECT 1 FROM t WHERE a = 1) PRINT 'x'; DELETE FROM t WHERE a IN (SELECT a FROM u)", "SELECT 1 FROM t WHERE a = 1", "SELECT a FROM u")

    def test_text_and_comments_are_not_code(self):
        self.check("-- SELECT 1 FROM a\n/* SELECT /* nested */ 2 FROM b */ PRINT 'SELECT 3 FROM c'; EXEC('SELECT 4 FROM d') SELECT [SELECT], 'it''s; ok' FROM e",
                   "SELECT [SELECT], 'it''s; ok' FROM e")

    def test_go_and_permissions(self):
        self.check("GRANT SELECT ON t TO u\nGO\nSELECT a FROM t\ngo 5\nSELECT go FROM b", "SELECT a FROM t", "SELECT go FROM b")

    def test_the_word_select_in_a_text(self):
        self.check("INSERT t VALUES ('SELECT 1 FROM x')")

    def test_unfinished_comment(self):
        self.check("SELECT a FROM t /* never closed SELECT b FROM u", "SELECT a FROM t")


class Describe(unittest.TestCase):
    def test_joins(self):
        info = infos("""SELECT * FROM dbo.A a JOIN dbo.B b ON b.x = a.x LEFT JOIN dbo.C c ON c.x = a.x AND c.y = b.y
            FULL OUTER JOIN D ON D.x = c.x CROSS JOIN E RIGHT JOIN F f ON f.x = 1 CROSS APPLY dbo.fn(a.x) g, H""")["Query"]
        self.assertEqual(edges(info), [
            ("INNER JOIN", ["dbo.A AS a"], "dbo.B AS b", "b.x = a.x"),
            ("LEFT JOIN", ["dbo.A AS a", "dbo.B AS b"], "dbo.C AS c", "c.x = a.x AND c.y = b.y"),
            ("FULL JOIN", ["dbo.C AS c"], "D", "D.x = c.x"),
            ("CROSS JOIN", ["D"], "E", ""),
            ("RIGHT JOIN", ["E"], "F", "f.x = 1"),
            ("CROSS APPLY", ["dbo.A AS a"], "dbo.fn(a.x) AS g", ""),
            ("comma", ["dbo.fn(a.x) AS g"], "H", "")])

    def test_subquery_tables_stay_out_of_the_outer_query(self):
        found = infos("SELECT * FROM a JOIN (SELECT b.x FROM b JOIN c ON c.i = b.i) s ON s.x = a.x WHERE a.y IN (SELECT y FROM d)")
        self.assertEqual([s.label for s in found["Query"]["sources"]], ["a", "subquery AS s"])
        self.assertEqual([s.label for s in found["Subquery s"]["sources"]], ["b", "c"])
        self.assertEqual([s.label for s in found["Subquery in WHERE"]["sources"]], ["d"])

    def test_titles(self):
        self.assertEqual(sorted(infos("WITH c AS (SELECT a FROM t UNION SELECT a FROM u) SELECT * FROM c")), ["CTE c (UNION part)", "Query"])
        self.assertEqual(list(infos("INSERT INTO dbo.T (a) SELECT a FROM u")), ["INSERT INTO dbo.T"])

    def test_same_table_twice_and_ctes(self):
        info = infos("WITH Tot AS (SELECT a FROM x) SELECT * FROM tot JOIN emp e ON e.a = tot.a JOIN emp m ON m.id = e.boss JOIN other.tot q ON q.a = m.a")["Query"]
        self.assertEqual([s.label for s in info["sources"]], ["tot (CTE)", "emp AS e", "emp AS m", "other.tot AS q"])
        self.assertEqual(len({s.id for s in info["sources"]}), 4)

    def test_details(self):
        info = infos("""SELECT DISTINCT TOP (10) PERCENT a AS 'two words', b = ISNULL(c, 0), SYSDATETIME() INTO #tmp FROM t
            WHERE a BETWEEN 1 AND 2 AND (b = 1 OR c = 'x AND y') AND d LIKE 'z%' GROUP BY a, b HAVING COUNT(*) > 1 OR a = 3 ORDER BY a DESC, b""")["Query"]
        self.assertEqual(info["columns"], [("a", "two words"), ("ISNULL(c, 0)", "b"), ("SYSDATETIME()", "")])
        self.assertEqual(info["where"], ["a BETWEEN 1 AND 2", "AND (b = 1 OR c = 'x AND y')", "AND d LIKE 'z%'"])
        self.assertEqual(info["having"], ["COUNT(*) > 1", "OR a = 3"])
        self.assertEqual((info["group_by"], info["order_by"], info["rows"], info["into"], info["distinct"]),
                         (["a", "b"], [("a", "DESC"), ("b", "ASC")], ["TOP 10 PERCENT"], "#tmp", True))

    def test_offset(self):
        self.assertEqual(infos("SELECT a FROM t ORDER BY a OFFSET 5 ROWS FETCH NEXT 10 ROWS ONLY")["Query"]["rows"], ["FETCH 10 ROWS", "OFFSET 5 ROWS"])

    def test_syntax_that_the_parser_does_not_know(self):
        self.assertEqual(infos("SELECT @s += a, @n -= 1 FROM t")["Query"]["columns"], [("a", "@s +="), ("1", "@n -=")])
        self.assertEqual(list(infos("INSERT #t WITH (TABLOCK) (a, b) SELECT a, b FROM u WITH (NOLOCK)")), ["INSERT INTO #t"])
        self.assertEqual(infos("SELECT a FROM t WHERE a !> 3 AND b !< 4")["Query"]["where"], ["a <= 3", "AND b >= 4"])
        self.assertEqual(infos("SELECT * FROM ::fn_helpcollations()")["Query"]["sources"][0].label, "fn_helpcollations()")

    def test_cte_with_a_change_that_cannot_be_parsed(self):
        text, problems = sdc.build_markdown("WITH c AS (SELECT a FROM t) DELETE FROM c WHERE a IN (SELECT a FROM u) OPTION (RECOMPILE); SELECT b FROM v")
        self.assertEqual(problems, [])
        self.assertEqual([line for line in text.splitlines() if line.startswith("## ")], ["## 1. CTE c", "## 2. Query", "## 3. Query"])

    def test_functions_are_shown_as_written(self):
        for text in ("DATEDIFF(day, a, b)", "DATENAME(weekday, d)", "EOMONTH(d)", "IIF(a = 1, 2, 3)", "ROW_NUMBER() OVER (PARTITION BY a ORDER BY b)", "TRY_CAST(x AS INT)"):
            self.assertEqual(infos(f"SELECT {text} FROM t")["Query"]["columns"], [(text, "")])


class Output(unittest.TestCase):
    def test_special_characters(self):
        text, problems = sdc.build_markdown("SELECT a | b AS [p|q], '`' FROM [my \"table\" #1] x JOIN [end] ON [end].a < x.b AND x.c = 'a|b'")
        self.assertEqual(problems, [])
        self.assertIn('t1["my #quot;table#quot; #35;1 AS x"]', text)
        self.assertIn("t1 ---|\"INNER JOIN<br/>[end].a #lt; x.b AND x.c = 'a#124;b'\"| t2", text)
        self.assertIn("| `a \\| b` | `p\\|q` |", text)
        self.assertIn("| ``'`'`` |", text)

    def test_problems_are_reported_and_the_rest_is_kept(self):
        text, problems = sdc.build_markdown("SELECT a FROM t; SELECT FROM WHERE (; SELECT b FROM u")
        self.assertEqual(len(problems), 1)
        self.assertIn("## Not read", text)
        self.assertIn("## 1. Query", text)
        self.assertNotIn("\x1b", text)

    def test_no_tables(self):
        text, _ = sdc.build_markdown("SELECT @x = 1; SELECT 2")
        self.assertIn("No queries that read from a table", text)
        self.assertIn("2 SELECTs without a table", text)

    def test_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "in"), Path(folder, "out")
            (source / "sub").mkdir(parents=True)
            (source / "a.sql").write_text("SELECT naïve FROM t", encoding="utf-8-sig")
            (source / "b.SQL").write_text("SELECT naïve FROM t", encoding="utf-16")
            (source / "sub" / "a.sql").write_bytes("SELECT naïve FROM t".encode("cp1252"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sdc.main([str(source), str(target)]), 0)
            self.assertIn("Wrote 3 of 3", out.getvalue())
            for name in ("a_diagram.md", "b_diagram.md", "sub/a_diagram.md"):
                self.assertIn("`naïve`", (target / name).read_text(encoding="utf-8"))

    def test_sample(self):
        text, problems = sdc.build_markdown(Path(__file__).parents[1].joinpath("samples", "orders_report.sql").read_text())
        self.assertEqual(problems, [])
        self.assertEqual(text.count("```mermaid"), 6)


if __name__ == "__main__":
    unittest.main()
