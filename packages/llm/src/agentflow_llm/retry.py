from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from agentflow_llm.errors import LLMTransientError

Sleep = Callable[[float], Awaitable[None]]


async def call_with_retry[R](
    call: Callable[[], Awaitable[R]],
    *,
    max_retries: int,
    base_delay_seconds: float,
    sleep: Sleep = asyncio.sleep,
) -> R:
    """Run ``call``; retry only LLMTransientError with exponential backoff (base * 2**attempt).

    Non-transient errors (4xx, invalid responses) propagate immediately. After the retry budget
    is spent the last transient error is raised.
    """
    attempt = 0
    while True:
        try:
            return await call()
        except LLMTransientError:
            if attempt >= max_retries:
                raise
            await sleep(base_delay_seconds * 2**attempt)
            attempt += 1
