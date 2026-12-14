import json
import sys
from pathlib import Path


def load(p):
    lines = Path(p).read_text(encoding="utf-8").splitlines()
    return {r["question_id"]: r for r in map(json.loads, lines)}


a, b = load(sys.argv[1]), load(sys.argv[2])
common = sorted(set(a) & set(b))
fixed = [q for q in common if not a[q]["correct"] and b[q]["correct"]]
broken = [q for q in common if a[q]["correct"] and not b[q]["correct"]]
ex = lambda d: 100 * sum(d[q]["correct"] for q in common) / len(common)
print(f"{len(common)} common questions: EX {ex(a):.1f}% -> {ex(b):.1f}%")
print(f"fixed: {len(fixed)}   broken: {len(broken)}   net: {len(fixed) - len(broken):+d}")
print("fixed ids: ", fixed)
print("broken ids:", broken)