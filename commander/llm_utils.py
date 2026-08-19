"""Retry wrapper for Anthropic rate limits (429 RateLimitError)."""
import asyncio

import anthropic


async def with_rate_limit_retry(coro_fn, max_retries: int = 2, base_delay_s: float = 15.0):
    for attempt in range(max_retries + 1):
        try:
            return await coro_fn()
        except anthropic.RateLimitError:
            if attempt == max_retries:
                raise
            delay = base_delay_s * (attempt + 1)
            print(f"  rate-limited (429), retrying in {delay:.0f}s "
                  f"(attempt {attempt + 1}/{max_retries})...")
            await asyncio.sleep(delay)
