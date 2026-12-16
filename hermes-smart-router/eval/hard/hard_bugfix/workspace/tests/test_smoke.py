import unittest
from decimal import Decimal
from paycore.ledger import Ledger
from paycore.money import convert


class SmokeTests(unittest.TestCase):
    def test_same_currency_convert(self):
        self.assertEqual(convert(Decimal("10.00"), "EUR", "EUR", {}), Decimal("10.00"))

    def test_basic_transfer(self):
        led = Ledger({"alice": "100.00", "bob": "0.00"})
        led.post_transfer("t1", "alice", "bob", "25.00")
        self.assertEqual(led.get_balance("alice"), Decimal("75.00"))
        self.assertEqual(led.get_balance("bob"), Decimal("25.00"))


if __name__ == "__main__":
    unittest.main()
