# Changelog

## 1.0.1 - 2026-12-24

- Reads queries that are followed by `FOR UPDATE`, `FOR READ ONLY` (cursors) or `WITH CHECK OPTION` (views)
- Reads queries without a semicolon before `KILL`, `BACKUP`, `RESTORE`, `ENABLE TRIGGER` or `DISABLE TRIGGER`

## 1.0.0

First public version, rewritten from an older batch script.

- Reads CTEs, `INSERT ... SELECT` and set operations as whole queries
- Works with current sqlglot versions; the old script reported "No tables found"
- Tables of a subquery no longer appear in the outer query, and joins connect the tables that their condition uses
- Handles names and conditions with quotes, brackets, `<`, `|` and other special characters
- Conditions keep their brackets, and `BETWEEN ... AND` is not split
- Shows functions as they are written
- Can run from the command line, and reads UTF-16 files
