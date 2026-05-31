import os
import sys
from decimal import Decimal

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from flask import Flask

from app.views.office.bills import (
    _display_note,
    _needs_reimburse,
    _parse_decimal,
    _paid_total,
    _planned_wallet_id,
)


class DummyPayment:
    def __init__(self, amount, note, wallet_id, reimbursed_at=None):
        self.amount = amount
        self.note = note
        self.wallet_id = wallet_id
        self.reimbursed_at = reimbursed_at


class DummyBill:
    def __init__(self, payments):
        self.payments = payments


def test_parse_decimal_valid():
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context():
        result = _parse_decimal("1000.50", "Jumlah")
    assert result == Decimal("1000.50")


def test_parse_decimal_invalid():
    app = Flask(__name__)
    app.secret_key = "test"
    with app.test_request_context():
        result = _parse_decimal("abc", "Jumlah")
    assert result is None


def test_planned_wallet_id_detects_marker():
    bill = DummyBill(
        payments=[
            DummyPayment(Decimal("0"), "planned_wallet", 7),
            DummyPayment(Decimal("10"), "paid", 3),
        ]
    )
    assert _planned_wallet_id(bill) == 7


def test_paid_total_ignores_planned_wallet_marker():
    bill = DummyBill(
        payments=[
            DummyPayment(Decimal("0"), "planned_wallet", 7),
            DummyPayment(Decimal("25"), "paid", 3),
        ]
    )
    assert _paid_total(bill) == Decimal("25")


def test_needs_reimburse_detects_marker():
    bill = DummyBill(
        payments=[
            DummyPayment(Decimal("10"), "needs_reimburse: kas kecil", 4),
        ]
    )
    assert _needs_reimburse(bill) is True


def test_display_note_strips_reimburse_prefix():
    assert _display_note("needs_reimburse: kas kecil") == "kas kecil"


def test_display_note_formats_vendor_credit():
    assert _display_note("vendor_credit") == "Kredit vendor"


def test_needs_reimburse_false_when_reimbursed_at_set():
    bill = DummyBill(
        payments=[
            DummyPayment(Decimal("10"), "needs_reimburse: kas kecil", 4, reimbursed_at=True),
        ]
    )
    assert _needs_reimburse(bill) is False
