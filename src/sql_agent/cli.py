import argparse
import asyncio

from sql_agent.graph.build import build_graph
from sql_agent.llm import get_llm
from sql_agent.mcp_client import MCPDatabase


async def run(db_url: str, question: str, hint: str) -> dict:
    async with MCPDatabase(db_url) as db:
        graph = build_graph(db, get_llm())
        return await graph.ainvoke({"question": question, "hint": hint})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("question")
    p.add_argument("--db", required=True, help="SQLAlchemy URL, e.g. sqlite:///C:/path/to/file.db")
    p.add_argument("--hint", default="")
    a = p.parse_args()
    out = asyncio.run(run(a.db, a.question, a.hint))
    print("SQL:", out.get("sql"))
    print("Attempts used:", out.get("attempts"), "| error:", out.get("error") or "-")
    r = out.get("masked_result") or out.get("result") or {}
    print("Columns:", r.get("columns"))
    for row in r.get("rows", [])[:10]:
        print(row)
    print("\nAnswer:", out.get("answer"))