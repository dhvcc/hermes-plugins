from __future__ import annotations

import time
from typing import Any, Callable


class RetryExhausted(Exception):
    pass


def dispatch_with_retry(
    job: dict[str, Any],
    send: Callable[[dict[str, Any]], tuple[int, dict[str, str]]],
    *,
    max_attempts: int = 4,
    base_delay_s: float = 0.1,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[int, dict[str, str]]:
    headers = job.setdefault("headers", {})
    last_status = 0
    for attempt in range(1, max_attempts + 1):
        headers["X-Attempt"] = str(attempt)
        status, resp_headers = send(job)
        last_status = status
        if 200 <= status < 300:
            return status, resp_headers
        if 400 <= status < 500:
            raise RetryExhausted(f"non-retryable HTTP {status}")
        if attempt < max_attempts:
            sleep(base_delay_s * (2 ** (attempt - 1)))
    raise RetryExhausted(f"failed after {max_attempts} attempts (last HTTP {last_status})")
