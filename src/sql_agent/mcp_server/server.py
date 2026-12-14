import argparse
import csv
import json
import sqlite3
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url

parser = argparse.ArgumentParser()
parser.add_argument("--db", required=True, help="SQLAlchemy URL")
parser.add_argument("--max-rows", type=int, default=200)
parser.add_argument("--timeout", type=int, default=30)
parser.add_argument("--no-values", action="store_true")
parser.add_argument("--docs-dir", default="", help="optional folder of <table>.csv column descriptions")
args = parser.parse_args()


def make_engine(url: str):
    u = make_url(url)
    if u.get_backend_name() == "sqlite" and u.database and u.database != ":memory:":
        uri = Path(u.database).resolve().as_uri() + "?mode=ro"  # works for C:\ paths
        return create_engine(
            "sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, check_same_thread=False)
        )
    return create_engine(url)  # for Postgres/MySQL, connect with a read-only DB user


engine = make_engine(args.db)
mcp = FastMCP("sql-database")


def _json(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


def _cell(v):
    return v[:100] + "…" if isinstance(v, str) and len(v) > 100 else v

def load_docs(table_name: str) -> dict:
    if not args.docs_dir:
        return {}
    path = next((p for p in Path(args.docs_dir).glob("*.csv") if p.stem.lower() == table_name.lower()), None)
    if path is None:
        return {}
    docs = {}
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("original_column_name") or "").strip().lower()
            text = " ".join(filter(None, [(row.get("column_description") or "").strip(),
                                          (row.get("value_description") or "").strip()]))
            if name and text:
                docs[name] = " ".join(text.split())[:300]
    return docs


@mcp.tool()
def get_dialect() -> str:
    """Return the SQL dialect name (sqlite, postgresql, mysql, ...)."""
    return _json({"dialect": engine.dialect.name})


@mcp.tool()
def list_tables() -> str:
    """List all table names."""
    return _json(inspect(engine).get_table_names())


@mcp.tool()
def describe_table(table_name: str) -> str:
    """Columns, primary key, foreign keys and 3 sample rows of a table."""
    insp = inspect(engine)
    quoted = engine.dialect.identifier_preparer.quote(table_name)
    columns = insp.get_columns(table_name)
    values = {}
    with engine.connect() as conn:
        rows = conn.exec_driver_sql(f"SELECT * FROM {quoted} LIMIT 3").fetchall()
        for c in ([] if args.no_values else columns):  # exact stored codes help the model filter correctly
            q = engine.dialect.identifier_preparer.quote(c["name"])
            try:
                found = [r[0] for r in conn.exec_driver_sql(
                    f"SELECT DISTINCT {q} FROM {quoted} WHERE {q} IS NOT NULL LIMIT 11").fetchall()]
            except Exception:
                continue
            if 0 < len(found) <= 10:
                values[c["name"]] = [_cell(v) for v in found]
    return _json({
        "columns": [{"name": c["name"], "type": str(c["type"])} for c in columns],
        "primary_key": insp.get_pk_constraint(table_name).get("constrained_columns", []),
        "foreign_keys": [
            {"columns": f["constrained_columns"], "ref_table": f["referred_table"],
             "ref_columns": f["referred_columns"]}
            for f in insp.get_foreign_keys(table_name)
        ],
        "sample_rows": [[_cell(v) for v in r] for r in rows],
        "values": values,
        "docs": load_docs(table_name),
    })


@mcp.tool()
def run_query(sql: str) -> str:
    """Execute one read-only SQL query. Returns columns/rows, or an error message."""
    try:
        with engine.connect() as conn:
            raw = conn.connection.driver_connection
            if engine.dialect.name == "sqlite":
                deadline = time.monotonic() + args.timeout
                raw.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
            try:
                result = conn.exec_driver_sql(sql)
                cols = list(result.keys())
                rows = result.fetchmany(args.max_rows + 1)
            finally:
                if engine.dialect.name == "sqlite":
                    raw.set_progress_handler(None, 0)
        return _json({"columns": cols, "rows": [list(r) for r in rows[:args.max_rows]],
                      "truncated": len(rows) > args.max_rows})
    except Exception as e:  # return errors as data so the agent can repair
        msg = f"{type(e).__name__}: {getattr(e, 'orig', e)}"
        if "interrupted" in msg:
            msg = (f"Query exceeded the {args.timeout}s timeout. Likely causes: a missing or wrong "
                   "join condition (cartesian product), joining on non-key columns, or a correlated "
                   "subquery inside an aggregate. Simplify: pre-aggregate in a derived table and join to it.")
        return _json({"error": msg})


if __name__ == "__main__":
    mcp.run()  # stdio transport. Never print() here: stdout is the protocol channel.