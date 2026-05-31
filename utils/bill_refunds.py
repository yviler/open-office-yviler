import datetime
from decimal import Decimal

from app import db
from app.models.office.wallets import WalletTransaction

_ZERO = Decimal("0")
_REFUND_TX_TYPE = "transfer"


def create_bill_refunds(
    bill,
    *,
    refund_date: datetime.date | None = None,
    created_by_user_id: int | None = None,
    description: str | None = None,
) -> Decimal:
    """
    Create refund wallet transactions for all paid bill payments.
    Returns the total refunded amount.
    """
    refund_date = refund_date or datetime.date.today()
    payment_ids = [
        payment.payment_id
        for payment in bill.payments
        if (payment.amount or _ZERO) > _ZERO
    ]
    if not payment_ids:
        return _ZERO

    existing_refunds = {
        row[0]
        for row in (
            db.session.query(WalletTransaction.source_id)
            .filter(
                WalletTransaction.source_table == "bill_payments",
                WalletTransaction.type == "bill_refund",
                WalletTransaction.source_id.in_(payment_ids),
            )
            .all()
        )
    }

    total_refunded = _ZERO
    for payment in bill.payments:
        amount = payment.amount or _ZERO
        if amount <= _ZERO or not payment.wallet_id:
            continue
        if payment.payment_id in existing_refunds:
            continue
        tx = WalletTransaction(
            tx_date=refund_date,
            from_wallet_id=None,
            to_wallet_id=payment.wallet_id,
            amount=amount,
            type=_REFUND_TX_TYPE,
            description=description or bill.description or f"Refund tagihan {bill.bill_id}",
            source_table="bill_payments",
            source_id=payment.payment_id,
            created_by_user_id=created_by_user_id,
        )
        db.session.add(tx)
        total_refunded += amount

    return total_refunded
