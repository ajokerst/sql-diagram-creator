# SQL Diagram Creator

Turns T-SQL scripts into Markdown. Every query gets a [Mermaid](https://mermaid.js.org) diagram of its tables and joins, and tables with its columns, conditions, grouping and sorting. GitHub, Azure DevOps wikis and VS Code show the diagrams as pictures.

```sql
SELECT TOP (50) c.Name, t.Total
FROM dbo.Customers c
JOIN totals t ON t.CustomerId = c.Id
LEFT JOIN dbo.Region r ON r.Id = c.RegionId AND r.Active = 1
```

becomes

```mermaid
flowchart LR
  t1["dbo.Customers AS c"]
  t2["totals AS t"]
  t3["dbo.Region AS r"]
  t1 ---|"INNER JOIN<br/>t.CustomerId = c.Id"| t2
  t1 ---|"LEFT JOIN<br/>r.Id = c.RegionId AND r.Active = 1"| t3
```

A full example: [the script](samples/orders_report.sql) and [the result](samples/orders_report_diagram.md).

## Use

Needs Python 3.10 or later. It only reads files and never connects to a database.

```
python -m pip install -r requirements.txt
python sql_diagram_creator.py C:\path\to\sql C:\path\to\output
```

| Command | What it does |
|---|---|
| `python sql_diagram_creator.py` | Asks for both folders in a window |
| `python sql_diagram_creator.py INPUT OUTPUT` | All `.sql` files, subfolders included |
| `... INPUT OUTPUT --no-recursive` | Without subfolders |
| `... script.sql OUTPUT` | One file |

`orders.sql` becomes `orders_diagram.md`, in the same subfolder. Existing files with that name are replaced. The exit code is 0, or 2 when something could not be read.

## What it reads

- Queries inside procedures, views, functions, `IF` blocks and cursors, with or without semicolons
- CTEs, subqueries, `UNION`/`EXCEPT`/`INTERSECT` and `INSERT ... SELECT`, each part under its own heading
- All join types, `CROSS APPLY` and `OUTER APPLY`, and the old comma style
- UTF-8, UTF-16 and Windows-1252 files

Rounded boxes are CTEs and subqueries. A line connects a table to the earlier tables that its `ON` condition mentions. Conditions longer than 90 characters are cut in the diagram and complete in the table below it.

## Limits

- `UPDATE`, `DELETE` and `MERGE` statements have no diagram of their own. Their CTEs and subqueries do.
- SQL inside text (dynamic SQL) is not read.
- `SELECT` without a table, such as `SELECT @x = 1`, is only counted.
- Spacing and keyword case are tidied, `!=` is shown as `<>` and `!>` as `<=`, and comments are left out. Function names stay as written.
- A query that cannot be parsed is listed under "Not read" at the end of the file; the others are still written. In a test with 475 public scripts (First Responder Kit, Ola Hallengren's maintenance solution and Microsoft's sample databases), 5 of about 8,500 queries were not read. Four of those are full-text searches with `LANGUAGE @variable`.

## Tests

```
python -m unittest discover -s tests -t .
```

## License

[MIT](LICENSE)
