import re

SENSITIVE = re.compile(r"(e-?mail|phone|ssn|password|passwd|credit.?card)", re.I)


def mask_result(result: dict) -> dict:
    cols = result.get("columns", [])
    hide = {i for i, c in enumerate(cols) if SENSITIVE.search(str(c))}
    rows = [["***" if i in hide else v for i, v in enumerate(r)] for r in result.get("rows", [])]
    return {**result, "rows": rows}