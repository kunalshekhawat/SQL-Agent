"""BIRD mini-dev execution-accuracy (EX) evaluation. Resumable."""
import argparse
import asyncio
import json
import random
import time
from collections import defaultdict
from pathlib import Path

from sql_agent.graph.build import build_graph
from sql_agent.llm import get_llm
from sql_agent.mcp_client import MCPDatabase


def load_questions(bird_dir: Path, limit: int, seed: int, exclude: set | None = None) -> list[dict]:
    qs = json.loads((bird_dir / "mini_dev_sqlite.json").read_text(encoding="utf-8"))
    qs = [q for q in qs if q["question_id"] not in (exclude or set())]
    if not limit or limit >= len(qs):
        return qs
    rng, groups, picked = random.Random(seed), defaultdict(list), []
    for q in qs:
        groups[q["difficulty"]].append(q)
    for items in groups.values():  # stratified by difficulty
        picked += rng.sample(items, round(limit * len(items) / len(qs)))
    return picked


def same_result(pred_rows, gold_rows) -> bool:
    return {tuple(r) for r in pred_rows} == {tuple(r) for r in gold_rows}


def report(path: Path) -> None:
    recs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    pct = lambda xs: f"{100 * sum(xs) / len(xs):.1f}%" if xs else "n/a"
    print(f"n={len(recs)}  EX={pct([r['correct'] for r in recs])}  "
          f"avg_failures={sum(r['attempts'] for r in recs) / len(recs):.2f}  "
          f"final_error_rate={pct([bool(r['error']) for r in recs])}  "
          f"avg_latency={sum(r['latency_s'] for r in recs) / len(recs):.1f}s")
    for d in ("simple", "moderate", "challenging"):
        rs = [r for r in recs if r["difficulty"] == d]
        print(f"  {d:<12} n={len(rs):<4} EX={pct([r['correct'] for r in rs])}")


async def run(args) -> None:
    bird, out = Path(args.bird_dir), Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = ({json.loads(l)["question_id"] for l in out.read_text(encoding="utf-8").splitlines()}
            if out.exists() else set())
    exclude = ({json.loads(l)["question_id"]
                for l in Path(args.exclude).read_text(encoding="utf-8").splitlines()}
               if args.exclude else set())
    by_db = defaultdict(list)
    for q in load_questions(bird, args.limit, args.seed, exclude):
        if q["question_id"] not in done:
            by_db[q["db_id"]].append(q)
    llm = get_llm()
    for db_id, items in by_db.items():
        url = f"sqlite:///{(bird / 'dev_databases' / db_id / f'{db_id}.sqlite').resolve().as_posix()}"
        docs = bird / "dev_databases" / db_id / "database_description"
        use_docs = docs.is_dir() and args.use_docs
        async with MCPDatabase(url, max_rows=100_000, docs_dir=str(docs) if use_docs else "") as db:
            graph = build_graph(db, llm, synthesize=False)
            for q in items:
                t0 = time.perf_counter()
                gold = await db.call("run_query", sql=q["SQL"])
                hint = "" if args.no_evidence else q.get("evidence", "")
                state = await graph.ainvoke({"question": q["question"], "hint": hint})
                pred = state.get("result") or {}
                correct = "error" not in gold and bool(pred) and same_result(pred["rows"], gold["rows"])
                rec = {"question_id": q["question_id"], "db_id": db_id, "difficulty": q["difficulty"],
                       "correct": correct, "attempts": state.get("attempts", 0),
                       "error": state.get("error", ""), "sql": state.get("sql", ""),
                       "gold_sql": q["SQL"], "latency_s": round(time.perf_counter() - t0, 2)}
                with out.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(rec) + "\n")
                print(f"[{q['question_id']}] {db_id} correct={correct}")
                await asyncio.sleep(args.sleep)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bird-dir", default="data/bird/minidev/MINIDEV")
    p.add_argument("--limit", type=int, default=50, help="0 = all 500")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--no-evidence", action="store_true")
    p.add_argument("--sleep", type=float, default=2.0)
    p.add_argument("--out", default="evals/results/run.jsonl")
    p.add_argument("--report-only", action="store_true")
    p.add_argument("--exclude", help="results JSONL whose question_ids are skipped (builds a disjoint set)")
    p.add_argument("--use-docs", action="store_true", help="pass BIRD column descriptions (off by default)")    
    a = p.parse_args()
    if not a.report_only:
        asyncio.run(run(a))
    report(Path(a.out))