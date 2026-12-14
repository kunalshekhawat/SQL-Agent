from typing import TypedDict


class AgentState(TypedDict, total=False):
    question: str
    hint: str
    dialect: str
    schema_text: str
    schema_map: dict      # {table: [columns]}, lowercase; used by the validator in Step 7
    sql: str
    error: str
    result: dict
    attempts: int         # failures so far
    history: list         # failed attempts fed back to the LLM
    answer: str
    blocked: str
    masked_result: dict