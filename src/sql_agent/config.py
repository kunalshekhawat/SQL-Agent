import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    model: str = os.getenv("SQL_AGENT_MODEL", "gemini-2.5-flash")
    provider: str = os.getenv("SQL_AGENT_PROVIDER", "gemini")  # "gemini" or "ollama"
    num_ctx: int = int(os.getenv("SQL_AGENT_NUM_CTX", "16384"))
    think: bool = os.getenv("SQL_AGENT_THINK", "1") == "1"
    max_attempts: int = int(os.getenv("SQL_AGENT_MAX_ATTEMPTS", "3"))  # total generations
    max_rows: int = int(os.getenv("SQL_AGENT_MAX_ROWS", "200"))
    query_timeout_s: int = int(os.getenv("SQL_AGENT_TIMEOUT_S", "30"))
    select_threshold: int = int(os.getenv("SQL_AGENT_SELECT_THRESHOLD", "15"))
    retry_on_empty: bool = os.getenv("SQL_AGENT_RETRY_ON_EMPTY", "1") == "1"
    requests_per_minute: int = int(os.getenv("SQL_AGENT_RPM", "12"))
    basic_prompt: bool = os.getenv("SQL_AGENT_BASIC_PROMPT", "0") == "1"
    value_hints: bool = os.getenv("SQL_AGENT_VALUE_HINTS", "0") == "1"
settings = Settings()