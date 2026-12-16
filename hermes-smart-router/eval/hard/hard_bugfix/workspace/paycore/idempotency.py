from __future__ import annotations

import threading
from typing import Any, Callable


class IdempotencyStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._results: dict[str, Any] = {}

    def execute_once(self, tenant_id: str, request_id: str, fn: Callable[[], Any]) -> Any:
        # BUG: drops tenant_id from key AND does check-then-act outside lock
        with self._lock:
            if request_id in self._results:
                return self._results[request_id]
        result = fn()
        with self._lock:
            self._results[request_id] = result
        return result
