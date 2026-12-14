from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.rate_limiters import InMemoryRateLimiter
from langchain_ollama import ChatOllama


from sql_agent.config import settings


def get_llm():
    if settings.provider == "ollama":  # local model: no quota, so no rate limiter
        extra = {} if settings.think else {"reasoning": False}  # only send the flag when turning thinking off
        llm = ChatOllama(model=settings.model, temperature=0, seed=7, num_ctx=settings.num_ctx, **extra)
        return llm.with_retry(stop_after_attempt=3)
    limiter = InMemoryRateLimiter(
        requests_per_second=settings.requests_per_minute / 60,  # 12 RPM = 0.2 per second
        check_every_n_seconds=0.1,
        max_bucket_size=1,  # no bursts: calls are spaced about 5 seconds apart
    )
    llm = ChatGoogleGenerativeAI(
        model=settings.model, temperature=0, max_retries=1, rate_limiter=limiter
    )
    return llm.with_retry(stop_after_attempt=6, wait_exponential_jitter=True)