import hashlib
import hmac
import threading
import time
import unittest
from decimal import Decimal

from paycore.idempotency import IdempotencyStore
from paycore.ledger import Ledger, LedgerError
from paycore.money import allocate_split, convert
from paycore.retry import RetryExhausted, dispatch_with_retry
from paycore.webhook import ReplayError, WebhookError, WebhookVerifier


def _sign(secret: str, ts: int, payload: bytes) -> str:
    return hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()


class HiddenPayCoreTests(unittest.TestCase):
    def test_01_convert_half_even(self):
        rates = {("USD", "EUR"): Decimal("0.5")}
        self.assertEqual(convert(Decimal("0.01"), "USD", "EUR", rates), Decimal("0.00"))
        self.assertEqual(convert(Decimal("0.03"), "USD", "EUR", rates), Decimal("0.02"))
        self.assertEqual(convert(Decimal("10.05"), "USD", "EUR", rates), Decimal("5.02"))

    def test_02_allocate_split_conserves_pennies_and_largest_remainder(self):
        parts = allocate_split(Decimal("100.00"), [1, 1, 1])
        self.assertEqual(sum(parts), Decimal("100.00"))
        self.assertEqual(parts, [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")])
        parts2 = allocate_split(Decimal("10.00"), [1, 2, 3])
        self.assertEqual(sum(parts2), Decimal("10.00"))
        self.assertEqual(parts2, [Decimal("1.67"), Decimal("3.33"), Decimal("5.00")])

    def test_03_idempotency_tenant_isolation(self):
        store = IdempotencyStore()
        r1 = store.execute_once("tenant-a", "req-001", lambda: {"tenant": "a"})
        r2 = store.execute_once("tenant-b", "req-001", lambda: {"tenant": "b"})
        self.assertEqual(r1, {"tenant": "a"})
        self.assertEqual(r2, {"tenant": "b"})

    def test_04_idempotency_concurrency_single_execution(self):
        store = IdempotencyStore()
        calls = 0
        calls_lock = threading.Lock()
        barrier = threading.Barrier(12)

        def slow_fn():
            nonlocal calls
            time.sleep(0.05)
            with calls_lock:
                calls += 1
                return f"charge-{calls}"

        out = []
        def worker():
            barrier.wait()
            out.append(store.execute_once("t1", "same-key", slow_fn))

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(calls, 1)
        self.assertEqual(len(set(out)), 1)

    def test_05_idempotency_failure_is_not_cached(self):
        store = IdempotencyStore()
        n = 0
        def flaky():
            nonlocal n
            n += 1
            if n == 1:
                raise RuntimeError("transient")
            return "ok"
        with self.assertRaises(RuntimeError):
            store.execute_once("t1", "k-err", flaky)
        self.assertEqual(store.execute_once("t1", "k-err", flaky), "ok")

    def test_06_ledger_overdraft_does_not_poison_cache(self):
        led = Ledger({"alice": "50.00", "bob": "10.00"})
        with self.assertRaises(LedgerError):
            led.post_transfer("bad-1", "alice", "bob", "60.00")
        self.assertEqual(led.get_balance("alice"), Decimal("50.00"))
        self.assertEqual(led.get_balance("bob"), Decimal("10.00"))

    def test_07_ledger_cumulative_refund_cap(self):
        led = Ledger({"alice": "100.00", "bob": "0.00"})
        led.post_transfer("orig", "alice", "bob", "80.00")
        led.refund("orig", "ref-1", "50.00")
        with self.assertRaises(LedgerError):
            led.refund("orig", "ref-2", "35.00")
        led.refund("orig", "ref-3", "30.00")
        self.assertEqual(led.get_balance("alice"), Decimal("100.00"))
        self.assertEqual(led.get_balance("bob"), Decimal("0.00"))

    def test_08_webhook_case_insensitive_and_tenant_replay(self):
        v = WebhookVerifier("shh", tolerance_s=300)
        ts = 1_760_000_000
        payload = b'{"ok":true}'
        sig = _sign("shh", ts, payload)
        headers = {"x-paycore-signature": sig, "x-paycore-timestamp": str(ts)}
        self.assertTrue(v.verify("t1", "evt-1", payload, headers, now_utc=float(ts + 10)))
        with self.assertRaises(ReplayError):
            v.verify("t1", "evt-1", payload, headers, now_utc=float(ts + 15))
        self.assertTrue(v.verify("t2", "evt-1", payload, headers, now_utc=float(ts + 15)))

    def test_09_webhook_rejects_future_timestamp_and_bad_sig_no_poison(self):
        v = WebhookVerifier("shh", tolerance_s=300)
        ts = 1_760_000_000
        payload = b"{}"
        bad_headers = {"X-PayCore-Signature": "deadbeef", "X-PayCore-Timestamp": str(ts)}
        with self.assertRaises(WebhookError):
            v.verify("t1", "evt-x", payload, bad_headers, now_utc=float(ts))
        good_headers = {"X-PayCore-Signature": _sign("shh", ts, payload), "X-PayCore-Timestamp": str(ts)}
        self.assertTrue(v.verify("t1", "evt-x", payload, good_headers, now_utc=float(ts)))
        fut_ts = ts + 500
        fut_headers = {"X-PayCore-Signature": _sign("shh", fut_ts, payload), "X-PayCore-Timestamp": str(fut_ts)}
        with self.assertRaises(WebhookError):
            v.verify("t1", "evt-fut", payload, fut_headers, now_utc=float(ts))

    def test_10_retry_429_respects_retry_after_and_does_not_mutate_job(self):
        orig_headers = {"Authorization": "Bearer abc"}
        job = {"url": "https://partner.test/hook", "headers": orig_headers}
        seen_attempts = []
        sleeps = []

        def send(req):
            seen_attempts.append(req["headers"].get("X-Attempt"))
            if len(seen_attempts) == 1:
                return 429, {"Retry-After": "2.5"}
            return 200, {}

        status, _ = dispatch_with_retry(job, send, max_attempts=3, base_delay_s=0.1, sleep=sleeps.append)
        self.assertEqual(status, 200)
        self.assertEqual(seen_attempts, ["1", "2"])
        self.assertEqual(sleeps, [2.5])
        self.assertNotIn("X-Attempt", orig_headers)
        self.assertEqual(job["headers"], {"Authorization": "Bearer abc"})

    def test_11_retry_400_is_not_retried(self):
        calls = 0
        def send(req):
            nonlocal calls
            calls += 1
            return 400, {}
        with self.assertRaises(RetryExhausted):
            dispatch_with_retry({"url": "x"}, send, max_attempts=4, sleep=lambda _: None)
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
