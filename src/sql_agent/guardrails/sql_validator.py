import sqlglot
from sqlglot import exp

DIALECTS = {"sqlite": "sqlite", "postgresql": "postgres", "mysql": "mysql"}
SET_OP = getattr(exp, "SetOperation", exp.Union)  # UNION/INTERSECT/EXCEPT across sqlglot versions
WRITE_NODES = tuple(
    getattr(exp, n)
    for n in ("Insert", "Update", "Delete", "Drop", "Create", "Command", "Alter", "AlterTable", "Merge")
    if hasattr(exp, n)
)


def validate_sql(sql: str, dialect: str, schema: dict[str, set[str]]) -> str | None:
    """Return None if the query is safe and consistent with the schema, else an error message."""
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECTS.get(dialect, dialect)) if s]
    except sqlglot.errors.SqlglotError as e:
        return f"Syntax error: {e}"
    if len(statements) != 1:
        return "Exactly one SQL statement is allowed."
    root = statements[0]
    if not isinstance(root, (exp.Select, SET_OP)):
        return "Only SELECT queries are allowed."
    if root.find(*WRITE_NODES) or root.args.get("into"):
        return "Write or DDL operations are not allowed."

    ctes = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    aliases: dict[str, str] = {}
    for t in root.find_all(exp.Table):
        name = t.name.lower()
        if name in ctes:
            continue
        if name not in schema:
            return f'Unknown table "{t.name}". Available tables: {sorted(schema)}'
        aliases[(t.alias or t.name).lower()] = name

    if not ctes:  # column checks are skipped when CTEs make scoping ambiguous
        selected = {a.alias.lower() for a in root.find_all(exp.Alias)}
        in_scope = set().union(*(schema[n] for n in aliases.values())) if aliases else set()
        for col in root.find_all(exp.Column):
            name = col.name.lower()
            if col.table:
                tbl = aliases.get(col.table.lower())
                if tbl and name not in schema[tbl]:
                    return (f'Column "{col.name}" does not exist in table "{tbl}". '
                            f"Columns: {sorted(schema[tbl])}")
            elif name not in in_scope and name not in selected:
                return (f'Unknown column "{col.name}". (If this is a string literal, '
                        "use single quotes.)")
    return None