"""Extend a completed Spider easy/medium run to hard/extra.
"""
import argparse
import asyncio
import sys
from collections import Counter
from pathlib import Path

from evals import run_spider as base

LEVELS = ("easy", "medium", "hard", "extra")
EXPECTED = {"easy": 248, "medium": 446, "hard": 174, "extra": 166}
ROOT = base.ROOT


def load_all(spider_dir, classifier):
    raw = base.read_json(spider_dir / "dev.json")
    questions = [dict(q, question_id=i,
                      difficulty=classifier.eval_hardness(q["sql"]))
                 for i, q in enumerate(raw)]
    counts = Counter(q["difficulty"] for q in questions)
    print("Dev distribution:", dict(counts))
    if counts != EXPECTED or len(questions) != 1034:
        raise RuntimeError("Unexpected Spider release or hardness distribution")
    return questions


def verified_records(out, questions):
    records = base.load_records(out, questions)
    for q in questions:
        r = records.get(q["question_id"])
        if r is None:
            continue
        if (r["question"] != q["question"] or r["gold_sql"] != q["query"]
                or type(r["correct"]) is not bool):
            raise RuntimeError(f"Invalid checkpoint payload: ID={q['question_id']}")
    return records


def validate_previous(args, previous_questions, settings):
    path = args.previous / "manifest.json"
    if not path.is_file():
        raise FileNotFoundError(f"Original manifest missing: {path}")
    saved = base.read_json(path)
    current = base.manifest_for(args, previous_questions, settings)
    if saved != current:
        changed = sorted(k for k in saved.keys() | current.keys()
                         if saved.get(k) != current.get(k))
        raise RuntimeError("Original run configuration differs in: " + ", ".join(changed)
                           + ". Restore the original run configuration; do not edit its manifest.")
    records = verified_records(args.previous, previous_questions)
    if len(records) != len(previous_questions):
        raise RuntimeError(f"Original run incomplete: {len(records)}/{len(previous_questions)}")
    print(f"Original run verified: {sum(r['correct'] for r in records.values())}/{len(records)} correct.")
    return records


def metrics(items, records):
    rows = [records[q["question_id"]] for q in items if q["question_id"] in records]
    n = len(rows)
    correct = sum(r["correct"] for r in rows)
    return {"total": len(items), "completed": n, "pending": len(items) - n,
            "correct": correct,
            "execution_accuracy_pct": round(100 * correct / n, 2) if n else None,
            "final_error_rate_pct": round(100 * sum(bool(r["error"]) for r in rows) / n, 2) if n else None,
            "avg_latency_s": round(sum(r["latency_s"] for r in rows) / n, 2) if n else None}


def report(args, questions, previous_records, remaining_questions):
    remaining_records = verified_records(args.out, remaining_questions)
    if previous_records.keys() & remaining_records.keys():
        raise RuntimeError("Overlapping checkpoint IDs")
    records = previous_records | remaining_records
    groups = [(d, [q for q in questions if q["difficulty"] == d]) for d in LEVELS]
    groups += [("easy_medium", [q for q in questions if q["difficulty"] in LEVELS[:2]]),
               ("hard_extra", remaining_questions), ("overall", questions)]
    summary = {}
    print("\nSpider 1.0 Dev — single-database execution accuracy")
    for name, items in groups:
        m = summary[name] = metrics(items, records)
        ex = f"{m['execution_accuracy_pct']:.2f}%" if m["completed"] else "n/a"
        err = f"{m['final_error_rate_pct']:.2f}%" if m["completed"] else "n/a"
        latency = f"{m['avg_latency_s']:.2f}s" if m["completed"] else "n/a"
        print(f"{name:12} {m['completed']:4}/{m['total']:<4} done | EX={ex} | errors={err} | avg latency={latency}")
    summary["complete"] = summary["overall"]["pending"] == 0
    summary["protocol"] = "spider-1.0-dev-single-db-ex"
    base.atomic_json(args.out / "summary.json", {k: summary[k] for k in ("hard", "extra", "hard_extra")} | {"overall": summary["hard_extra"], "complete": summary["hard_extra"]["pending"] == 0})
    base.atomic_json(args.out / "combined_summary.json", summary)
    if not summary["complete"]:
        print("PARTIAL: overall EX is on completed questions only, not all 1,034.")
    else:
        print(f"COMPLETE: {summary['overall']['correct']}/1034 correct.")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--spider-dir", type=Path, default=ROOT / "data/spider")
    p.add_argument("--official-dir", type=Path, default=ROOT / "data/spider-official-eval")
    p.add_argument("--previous", type=Path, default=ROOT / "evals/results/spider_easy_medium")
    p.add_argument("--out", type=Path, default=ROOT / "evals/results/spider_hard_extra")
    p.add_argument("--difficulty", choices=("hard", "extra", "both"), default="both",
                   help="Which pending cases to run; manifest always covers both levels")
    p.add_argument("--max-questions", type=int, default=100, help="0 = all pending in selected levels")
    p.add_argument("--sleep", type=float, default=2.0)
    p.add_argument("--sql-timeout", type=float, default=30)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--report-only", action="store_true")
    args = p.parse_args()
    if args.max_questions < 0 or args.sleep < 0 or args.sql_timeout <= 0:
        p.error("Invalid batch size, delay or timeout")
    for field in ("spider_dir", "official_dir", "previous", "out"):
        setattr(args, field, getattr(args, field).resolve())
    if args.previous == args.out or args.previous in args.out.parents or args.out in args.previous.parents:
        p.error("Previous and new output directories must be separate and non-nested")
    sys.path.insert(0, str(args.official_dir))
    from evaluation import Evaluator
    from exec_eval import result_eq
    from sql_agent.config import settings

    questions = load_all(args.spider_dir, Evaluator())
    previous = [q for q in questions if q["difficulty"] in LEVELS[:2]]
    remaining = [q for q in questions if q["difficulty"] in LEVELS[2:]]
    previous_records = validate_previous(args, previous, settings)
    manifest = base.manifest_for(args, remaining, settings)
    manifest["protocol"] = "spider-1.0-dev-hard-extra-single-db-ex-v1"
    manifest["extension_sha256"] = base.sha256(Path(__file__))
    manifest["previous_manifest_sha256"] = base.sha256(args.previous / "manifest.json")
    # Bind the combined report to the original completed checkpoint contents.
    manifest["previous_cases_sha256"] = {str(qid): base.sha256(base.case_path(args.previous, qid))
                                        for qid in sorted(previous_records)}
    if args.prepare:
        for q in remaining:
            gold = base.execute_readonly(base.database_path(args.spider_dir, q["db_id"]), q["query"], args.sql_timeout)
            if not base.same_result(gold, gold, bool(q["sql"]["orderBy"]), result_eq):
                raise RuntimeError(f"Gold self-comparison failed: ID={q['question_id']}")
        print(f"Preflight passed: {len(remaining)} remaining gold SQL queries. No Gemini calls.")
        return
    if args.report_only and not (args.out / "manifest.json").exists():
        raise FileNotFoundError("No remaining evaluation run at the output directory")
    base.ensure_manifest(args.out, manifest)
    if not args.report_only:
        # base.run validates checkpoints against its input list, so always pass all
        # 340 cases. For a single level use a shallow wrapper that limits pending
        # items while preserving the complete allowed checkpoint set.
        if args.difficulty == "both":
            run_questions = remaining
        else:
            # Keep other-level completed IDs visible to base.load_records; omit
            # only pending cases of the other level. No checkpoint is discarded.
            done = verified_records(args.out, remaining)
            run_questions = [q for q in remaining if q["difficulty"] == args.difficulty
                             or q["question_id"] in done]
        try:
            asyncio.run(base.run(args, run_questions, result_eq))
        except KeyboardInterrupt:
            print("Interrupted. All completed checkpoints retained.")
        finally:
            report(args, questions, previous_records, remaining)
    else:
        report(args, questions, previous_records, remaining)


if __name__ == "__main__":
    main()
