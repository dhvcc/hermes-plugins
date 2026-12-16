from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


class LedgerError(Exception):
    pass


@dataclass(frozen=True)
class Transaction:
    tx_id: str
    debit_acct: str
    credit_acct: str
    amount: Decimal
    refund_of: str | None = None


class Ledger:
    def __init__(self, initial_balances: dict[str, Decimal | str] | None = None) -> None:
        self._initial: dict[str, Decimal] = {
            k: Decimal(str(v)) for k, v in (initial_balances or {}).items()
        }
        self._entries: list[Transaction] = []
        self._by_id: dict[str, Transaction] = {}
        self._balance_cache: dict[str, Decimal] = dict(self._initial)

    def get_balance(self, account: str) -> Decimal:
        if account in self._balance_cache:
            return self._balance_cache[account]
        bal = self._initial.get(account, Decimal("0.00"))
        for tx in self._entries:
            if tx.debit_acct == account:
                bal -= tx.amount
            if tx.credit_acct == account:
                bal += tx.amount
        self._balance_cache[account] = bal
        return bal

    def post_transfer(self, tx_id: str, debit_acct: str, credit_acct: str, amount: Decimal | str,
                      *, allow_overdraft: bool = False) -> Transaction:
        amt = Decimal(str(amount))
        if amt <= 0:
            raise LedgerError("amount must be positive")
        if tx_id in self._by_id:
            raise LedgerError(f"duplicate tx_id {tx_id}")
        # BUG: updates cache BEFORE overdraft check!
        new_debit = self.get_balance(debit_acct) - amt
        new_credit = self.get_balance(credit_acct) + amt
        self._balance_cache[debit_acct] = new_debit
        self._balance_cache[credit_acct] = new_credit
        if not allow_overdraft and new_debit < Decimal("0.00"):
            raise LedgerError(f"insufficient funds in {debit_acct}")
        tx = Transaction(tx_id=tx_id, debit_acct=debit_acct, credit_acct=credit_acct, amount=amt)
        self._entries.append(tx)
        self._by_id[tx_id] = tx
        return tx

    def refund(self, orig_tx_id: str, refund_tx_id: str, amount: Decimal | str) -> Transaction:
        orig = self._by_id.get(orig_tx_id)
        if orig is None:
            raise LedgerError(f"unknown original tx {orig_tx_id}")
        amt = Decimal(str(amount))
        if amt <= 0 or amt > orig.amount:
            # BUG: checks only single refund <= orig.amount, ignoring cumulative prior refunds!
            raise LedgerError("invalid refund amount")
        tx = self.post_transfer(refund_tx_id, orig.credit_acct, orig.debit_acct, amt, allow_overdraft=True)
        replaced = Transaction(tx.tx_id, tx.debit_acct, tx.credit_acct, tx.amount, refund_of=orig_tx_id)
        self._entries[-1] = replaced
        self._by_id[refund_tx_id] = replaced
        return replaced
