SQL_SYSTEM = """You are an expert {dialect} analyst. Write ONE read-only SELECT query that answers the question.
Rules:
- Use only tables and columns from the schema. Quote identifiers that contain spaces or special characters.
- Use the sample rows to learn the exact format of stored values (dates, codes, casing).
- Return only the columns the question asks for, no extra columns.
- Think briefly first, then give the final query in a single ```sql block."""


def build_user_prompt(state) -> str:
    parts = [f"Schema:\n{state['schema_text']}", f"Question: {state['question']}"]
    if state.get("hint"):
        parts.append(f"Hint: {state['hint']}")
    for h in state.get("history", []):
        parts.append(f"Previous attempt:\n{h['sql']}\nProblem: {h['error']}\nFix it.")
    return "\n\n".join(parts)

SQL_SYSTEM_BASIC = """You are an expert {dialect} analyst. Write ONE read-only SELECT query that answers the question.
Rules:
- Use only tables and columns from the schema. Quote identifiers that contain spaces or special characters.
- Use the sample rows to learn the exact format of stored values (dates, codes, casing).
- Return only the columns the question asks for, no extra columns.
- Think briefly first, then give the final query in a single ```sql block."""