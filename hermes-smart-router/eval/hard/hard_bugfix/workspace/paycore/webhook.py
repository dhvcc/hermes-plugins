from __future__ import annotations

import hashlib
import hmac
from datetime import datetime


class WebhookError(Exception):
    pass


class ReplayError(WebhookError):
    pass


class WebhookVerifier:
    def __init__(self, secret: str, tolerance_s: int = 300) -> None:
        self._secret = secret.encode("utf-8")
        self._tolerance_s = tolerance_s
        self._seen: set[str] = set()

    def verify(self, tenant_id: str, event_id: str, payload: bytes, headers: dict[str, str],
               *, now_utc: float | None = None) -> bool:
        sig = headers.get("X-PayCore-Signature")
        ts_raw = headers.get("X-PayCore-Timestamp")
        if not sig or not ts_raw:
            raise WebhookError("missing signature or timestamp header")
        try:
            ts = int(ts_raw)
        except ValueError as exc:
            raise WebhookError("invalid timestamp") from exc

        now = now_utc if now_utc is not None else datetime.now().timestamp()
        if now - ts > self._tolerance_s:
            raise WebhookError("timestamp expired")

        if event_id in self._seen:
            raise ReplayError("duplicate event")
        self._seen.add(event_id)

        msg = f"{ts}.".encode("utf-8") + payload
        expected = hmac.new(self._secret, msg, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise WebhookError("invalid signature")
        return True
