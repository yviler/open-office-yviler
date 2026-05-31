import datetime
from decimal import Decimal

from sqlalchemy import func

from app import db
from app.models.office.purchases import Purchase, PurchaseLine
from app.models.office.wallets import WalletTransaction

_ZERO = Decimal("0")


def day_key(day: datetime.date) -> int:
    return int(day.strftime("%Y%m%d"))


def day_from_key(key: int) -> datetime.date:
    return datetime.datetime.strptime(str(key), "%Y%m%d").date()


def get_purchase_day_summary(source: str, day: datetime.date) -> dict:
    purchase_ids = [
        row[0]
        for row in (
            db.session.query(Purchase.purchase_id)
            .filter(
                Purchase.source == source,
                Purchase.is_draft.is_(False),
                Purchase.date == day,
            )
            .all()
        )
    ]
    if not purchase_ids:
        return {
            "purchase_ids": [],
            "purchase_count": 0,
            "line_count": 0,
            "total": _ZERO,
        }

    total, line_count = (
        db.session.query(
            func.coalesce(func.sum(PurchaseLine.qty * PurchaseLine.price), 0),
            func.count(PurchaseLine.line_id),
        )
        .filter(PurchaseLine.purchase_id.in_(purchase_ids))
        .one()
    )

    total_value = total or _ZERO
    if not isinstance(total_value, Decimal):
        total_value = Decimal(total_value)

    return {
        "purchase_ids": purchase_ids,
        "purchase_count": len(purchase_ids),
        "line_count": int(line_count or 0),
        "total": total_value,
    }


def move_purchase_day(
    *,
    source: str,
    old_date: datetime.date,
    new_date: datetime.date,
    tx_type: str,
):
    summary = get_purchase_day_summary(source, old_date)
    if not summary["purchase_ids"]:
        raise ValueError("purchase_day_missing")

    purchases = (
        db.session.query(Purchase)
        .filter(Purchase.purchase_id.in_(summary["purchase_ids"]))
        .all()
    )
    for purchase in purchases:
        purchase.date = new_date

    if summary["purchase_ids"]:
        (
            db.session.query(WalletTransaction)
            .filter(
                WalletTransaction.source_table == "purchases",
                WalletTransaction.source_id.in_(summary["purchase_ids"]),
                WalletTransaction.type == tx_type,
            )
            .update({"tx_date": new_date}, synchronize_session=False)
        )

    return summary


def cancel_purchase_day(
    *,
    source: str,
    day: datetime.date,
    tx_type: str,
    refund_type: str,
    refund_description: str,
    acted_by_user_id: int | None = None,
    refund_date: datetime.date | None = None,
):
    summary = get_purchase_day_summary(source, day)
    if not summary["purchase_ids"]:
        raise ValueError("purchase_day_missing")

    refund_date = refund_date or datetime.date.today()
    existing_refunds = {
        row[0]
        for row in (
            db.session.query(WalletTransaction.source_id)
            .filter(
                WalletTransaction.source_table == "purchases",
                WalletTransaction.source_id.in_(summary["purchase_ids"]),
                WalletTransaction.type == refund_type,
            )
            .all()
        )
    }

    refunded_total = _ZERO
    txs = (
        db.session.query(WalletTransaction)
        .filter(
            WalletTransaction.source_table == "purchases",
            WalletTransaction.source_id.in_(summary["purchase_ids"]),
            WalletTransaction.type == tx_type,
            WalletTransaction.from_wallet_id.isnot(None),
        )
        .all()
    )
    for tx in txs:
        amount = tx.amount or _ZERO
        if amount <= _ZERO or not tx.from_wallet_id:
            continue
        if tx.source_id in existing_refunds:
            continue
        db.session.add(
            WalletTransaction(
                tx_date=refund_date,
                from_wallet_id=None,
                to_wallet_id=tx.from_wallet_id,
                amount=amount,
                type=refund_type,
                description=refund_description,
                source_table="purchases",
                source_id=tx.source_id,
                created_by_user_id=acted_by_user_id,
            )
        )
        refunded_total += amount

    db.session.query(PurchaseLine).filter(
        PurchaseLine.purchase_id.in_(summary["purchase_ids"])
    ).delete(synchronize_session=False)
    db.session.query(Purchase).filter(
        Purchase.purchase_id.in_(summary["purchase_ids"])
    ).delete(synchronize_session=False)

    summary["refunded_total"] = refunded_total
    return summary
