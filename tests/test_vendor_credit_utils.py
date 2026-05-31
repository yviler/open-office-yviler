from decimal import Decimal

import pytest

from utils.vendor_credit_utils import plan_vendor_bulk_payment


def test_plan_vendor_bulk_payment_exact_without_credit():
    plan = plan_vendor_bulk_payment(
        bill_rows=[
            (11, Decimal("40")),
            (12, Decimal("60")),
        ],
        available_credit=Decimal("25"),
        wallet_payment=Decimal("100"),
        use_credit=False,
    )

    assert plan.credit_to_apply == Decimal("0")
    assert plan.wallet_used_for_bills == Decimal("100")
    assert plan.new_credit_amount == Decimal("0")
    assert [(row.bill_id, row.credit_amount, row.wallet_amount) for row in plan.allocations] == [
        (11, Decimal("0"), Decimal("40")),
        (12, Decimal("0"), Decimal("60")),
    ]


def test_plan_vendor_bulk_payment_applies_credit_then_creates_new_credit():
    plan = plan_vendor_bulk_payment(
        bill_rows=[
            (21, Decimal("50")),
            (22, Decimal("30")),
        ],
        available_credit=Decimal("20"),
        wallet_payment=Decimal("90"),
        use_credit=True,
    )

    assert plan.credit_to_apply == Decimal("20")
    assert plan.net_due_after_credit == Decimal("60")
    assert plan.wallet_used_for_bills == Decimal("60")
    assert plan.new_credit_amount == Decimal("30")
    assert [(row.bill_id, row.credit_amount, row.wallet_amount) for row in plan.allocations] == [
        (21, Decimal("20"), Decimal("30")),
        (22, Decimal("0"), Decimal("30")),
    ]


def test_plan_vendor_bulk_payment_credit_can_cover_all_bills():
    plan = plan_vendor_bulk_payment(
        bill_rows=[
            (31, Decimal("25")),
            (32, Decimal("15")),
        ],
        available_credit=Decimal("50"),
        wallet_payment=Decimal("0"),
        use_credit=True,
    )

    assert plan.credit_to_apply == Decimal("40")
    assert plan.wallet_used_for_bills == Decimal("0")
    assert plan.new_credit_amount == Decimal("0")
    assert [(row.bill_id, row.credit_amount, row.wallet_amount) for row in plan.allocations] == [
        (31, Decimal("25"), Decimal("0")),
        (32, Decimal("15"), Decimal("0")),
    ]


def test_plan_vendor_bulk_payment_can_leave_newer_bills_unpaid():
    plan = plan_vendor_bulk_payment(
        bill_rows=[
            (41, Decimal("70")),
            (42, Decimal("10")),
        ],
        available_credit=Decimal("15"),
        wallet_payment=Decimal("40"),
        use_credit=True,
    )

    assert plan.credit_to_apply == Decimal("15")
    assert plan.wallet_used_for_bills == Decimal("40")
    assert plan.total_applied_to_bills == Decimal("55")
    assert plan.remaining_open_amount == Decimal("25")
    assert [(row.bill_id, row.credit_amount, row.wallet_amount) for row in plan.allocations] == [
        (41, Decimal("15"), Decimal("40")),
        (42, Decimal("0"), Decimal("0")),
    ]


def test_plan_vendor_bulk_payment_partial_spills_into_next_oldest_bill():
    plan = plan_vendor_bulk_payment(
        bill_rows=[
            (51, Decimal("30")),
            (52, Decimal("50")),
        ],
        available_credit=Decimal("0"),
        wallet_payment=Decimal("67"),
        use_credit=False,
    )

    assert plan.wallet_used_for_bills == Decimal("67")
    assert plan.remaining_open_amount == Decimal("13")
    assert [(row.bill_id, row.credit_amount, row.wallet_amount) for row in plan.allocations] == [
        (51, Decimal("0"), Decimal("30")),
        (52, Decimal("0"), Decimal("37")),
    ]


def test_plan_vendor_bulk_payment_requires_some_credit_or_wallet_amount():
    with pytest.raises(ValueError, match="no_payment_to_apply"):
        plan_vendor_bulk_payment(
            bill_rows=[
                (61, Decimal("70")),
            ],
            available_credit=Decimal("0"),
            wallet_payment=Decimal("0"),
            use_credit=False,
        )
