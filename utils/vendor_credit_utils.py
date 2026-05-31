from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


_ZERO = Decimal("0")


@dataclass(frozen=True)
class VendorBillAllocation:
    bill_id: int
    remaining: Decimal
    credit_amount: Decimal
    wallet_amount: Decimal

    @property
    def total_amount(self) -> Decimal:
        return self.credit_amount + self.wallet_amount


@dataclass(frozen=True)
class VendorBulkPaymentPlan:
    allocations: list[VendorBillAllocation]
    total_open_amount: Decimal
    available_credit: Decimal
    credit_to_apply: Decimal
    wallet_payment: Decimal
    wallet_used_for_bills: Decimal
    new_credit_amount: Decimal

    @property
    def net_due_after_credit(self) -> Decimal:
        return self.total_open_amount - self.credit_to_apply

    @property
    def total_applied_to_bills(self) -> Decimal:
        return self.credit_to_apply + self.wallet_used_for_bills

    @property
    def remaining_open_amount(self) -> Decimal:
        remaining = self.total_open_amount - self.total_applied_to_bills
        return remaining if remaining > _ZERO else _ZERO


def plan_vendor_bulk_payment(
    *,
    bill_rows: list[tuple[int, Decimal]],
    available_credit: Decimal,
    wallet_payment: Decimal,
    use_credit: bool,
) -> VendorBulkPaymentPlan:
    total_open_amount = sum(
        (remaining for _bill_id, remaining in bill_rows if remaining > _ZERO),
        _ZERO,
    )
    normalized_credit = max(available_credit or _ZERO, _ZERO)
    normalized_wallet_payment = max(wallet_payment or _ZERO, _ZERO)
    credit_budget = min(normalized_credit, total_open_amount) if use_credit else _ZERO
    if total_open_amount <= _ZERO:
        return VendorBulkPaymentPlan(
            allocations=[],
            total_open_amount=_ZERO,
            available_credit=normalized_credit,
            credit_to_apply=_ZERO,
            wallet_payment=normalized_wallet_payment,
            wallet_used_for_bills=_ZERO,
            new_credit_amount=normalized_wallet_payment,
        )

    if credit_budget <= _ZERO and normalized_wallet_payment <= _ZERO:
        raise ValueError("no_payment_to_apply")

    remaining_credit_budget = credit_budget
    remaining_wallet_budget = normalized_wallet_payment
    allocations: list[VendorBillAllocation] = []

    for bill_id, remaining in bill_rows:
        if remaining <= _ZERO:
            continue
        credit_amount = min(remaining, remaining_credit_budget)
        remaining_credit_budget -= credit_amount
        unpaid_after_credit = remaining - credit_amount
        wallet_amount = min(unpaid_after_credit, remaining_wallet_budget)
        remaining_wallet_budget -= wallet_amount
        allocations.append(
            VendorBillAllocation(
                bill_id=bill_id,
                remaining=remaining,
                credit_amount=credit_amount,
                wallet_amount=wallet_amount,
            )
        )

    wallet_used_for_bills = normalized_wallet_payment - remaining_wallet_budget
    new_credit_amount = normalized_wallet_payment - wallet_used_for_bills

    return VendorBulkPaymentPlan(
        allocations=allocations,
        total_open_amount=total_open_amount,
        available_credit=normalized_credit,
        credit_to_apply=credit_budget,
        wallet_payment=normalized_wallet_payment,
        wallet_used_for_bills=wallet_used_for_bills,
        new_credit_amount=new_credit_amount,
    )
