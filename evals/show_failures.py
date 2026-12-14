import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
BIRD = Path("data/bird/minidev/MINIDEV/mini_dev_sqlite.json")
meta = {q["question_id"]: q for q in json.loads(BIRD.read_text(encoding="utf-8"))}
recs = [json.loads(l) for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()]
wrong = [r for r in recs if not r["correct"]]
limit = int(sys.argv[2]) if len(sys.argv) > 2 else len(wrong)
print(f"{len(wrong)} wrong out of {len(recs)}\n")
for r in wrong[:limit]:
    print(f"--- [{r['question_id']}] {r['db_id']} ({r['difficulty']})  error={r['error'] or '-'}")
    print("Q:   ", meta[r["question_id"]]["question"])
    print("HINT:", meta[r["question_id"]].get("evidence", ""))
    print("PRED:", r["sql"])
    print("GOLD:", r["gold_sql"])
    print()