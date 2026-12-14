import re

MAX_LEN = 1000
PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|rules)",
    r"disregard .{0,30}(rules|instructions)",
    r"system prompt",
    r"\b(drop|truncate)\s+table\b",
    r"\bdelete\s+from\b",
    r"\binsert\s+into\b",
    r"\bupdate\s+\w+\s+set\b",
]


def check_question(question: str) -> str | None:
    """First-layer heuristic filter. The SQL validator and the read-only DB are the real protection."""
    if len(question) > MAX_LEN:
        return "question too long"
    if any(re.search(p, question, re.I) for p in PATTERNS):
        return "possible prompt injection or destructive request"
    return None