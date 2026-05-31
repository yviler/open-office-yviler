from __future__ import annotations

import datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import selectinload

from app import db
from app.models.office.vendors import Bill, BillPayment, Vendor, VendorCredit
from app.models.office.wallets import Wallet, WalletTransaction
from utils.input_parsers import normalize_money
from utils.vendor_credit_utils import plan_vendor_bulk_payment

_ZERO = Decimal("0")
_BULK_PAYMENT_NOTE = "bulk_vendor_payment"
_VENDOR_CREDIT_NOTE = "vendor_credit"
_VENDOR_CREDIT_CREATE_NOTE = "bulk_vendor_overpayment"


def parse_vendor_payment_amount(raw_value: str | None) -> Decimal:
    if raw_value is None or raw_value == "":
        return _ZERO
    try:
        amount = Decimal(normalize_money(raw_value) or "")
    except (InvalidOperation, TypeError):
        raise ValueError("payment_amount_invalid")
    if amount < _ZERO:
        raise ValueError("payment_amount_invalid")
    return amount


def paid_total_for_bill(bill: Bill) -> Decimal:
    return sum(
        ((payment.amount or _ZERO) for payment in bill.payments if (payment.amount or _ZERO) > _ZERO),
        _ZERO,
    )


def remaining_for_bill(bill: Bill) -> Decimal:
    remaining = (bill.amount or _ZERO) - paid_total_for_bill(bill)
    return remaining if remaining > _ZERO else _ZERO


def get_vendor_credit_balance(vendor_id: int) -> Decimal:
    return (
        db.session.query(db.func.coalesce(db.func.sum(VendorCredit.remaining_amount), 0))
        .filter(
            VendorCredit.vendor_id == vendor_id,
            VendorCredit.remaining_amount > _ZERO,
        )
        .scalar()
        or _ZERO
    )


def get_vendor_credit_lots(vendor_id: int) -> list[VendorCredit]:
    return (
        db.session.query(VendorCredit)
        .filter(
            VendorCredit.vendor_id == vendor_id,
            VendorCredit.remaining_amount > _ZERO,
        )
        .order_by(VendorCredit.credit_date.asc(), VendorCredit.credit_id.asc())
        .all()
    )


def get_vendor_open_bills(vendor_id: int) -> list[Bill]:
    return (
        db.session.query(Bill)
        .options(selectinload(Bill.payments))
        .filter(Bill.vendor_id == vendor_id, Bill.status.in_(["unpaid", "partial"]))
        .order_by(Bill.bill_date.asc(), Bill.bill_id.asc())
        .all()
    )


def get_vendor_payment_summary(vendor_id: int) -> dict[str, Decimal]:
    outstanding = sum(
        (remaining_for_bill(bill) for bill in get_vendor_open_bills(vendor_id)),
        _ZERO,
    )
    credit = get_vendor_credit_balance(vendor_id)
    return {
        "outstanding": outstanding,
        "credit": credit,
        "payable_after_credit": max(outstanding - credit, _ZERO),
        "credit_after_open_bills": max(credit - outstanding, _ZERO),
        "net_balance": outstanding - credit,
    }


def settle_vendor_bulk_payment(
    *,
    vendor: Vendor,
    payment_date: datetime.date,
    wallet_id: int | None,
    wallet_payment: Decimal,
    use_credit: bool,
    created_by_user_id: int | None,
):
    bills = get_vendor_open_bills(vendor.vendor_id)
    if not bills:
        raise ValueError("no_open_bills")

    remaining_by_bill = {
        bill.bill_id: remaining_for_bill(bill)
        for bill in bills
    }
    bill_rows = [
        (bill.bill_id, remaining_by_bill[bill.bill_id])
        for bill in bills
        if remaining_by_bill[bill.bill_id] > _ZERO
    ]
    if not bill_rows:
        raise ValueError("no_open_bills")

    credit_lots = get_vendor_credit_lots(vendor.vendor_id)
    available_credit = sum((lot.remaining_amount or _ZERO for lot in credit_lots), _ZERO)
    plan = plan_vendor_bulk_payment(
        bill_rows=bill_rows,
        available_credit=available_credit,
        wallet_payment=wallet_payment,
        use_credit=use_credit,
    )
    if plan.total_applied_to_bills <= _ZERO and plan.new_credit_amount <= _ZERO:
        raise ValueError("no_payment_to_apply")

    bill_map = {bill.bill_id: bill for bill in bills}
    credit_lot_queue = [lot for lot in credit_lots if (lot.remaining_amount or _ZERO) > _ZERO]

    for allocation in plan.allocations:
        bill = bill_map[allocation.bill_id]

        if allocation.credit_amount > _ZERO:
            remaining_credit_to_apply = allocation.credit_amount
            for lot in credit_lot_queue:
                lot_remaining = lot.remaining_amount or _ZERO
                if remaining_credit_to_apply <= _ZERO:
                    break
                if lot_remaining <= _ZERO:
                    continue
                applied_amount = min(lot_remaining, remaining_credit_to_apply)
                lot.remaining_amount = lot_remaining - applied_amount
                db.session.add(
                    BillPayment(
                        bill_id=bill.bill_id,
                        wallet_id=lot.wallet_id,
                        payment_date=payment_date,
                        amount=applied_amount,
                        tx_id=None,
                        vendor_credit_id=lot.credit_id,
                        note=_VENDOR_CREDIT_NOTE,
                    )
                )
                remaining_credit_to_apply -= applied_amount

        if allocation.wallet_amount > _ZERO:
            if not wallet_id:
                raise ValueError("wallet_required")
            tx = WalletTransaction(
                tx_date=payment_date,
                from_wallet_id=wallet_id,
                to_wallet_id=None,
                amount=allocation.wallet_amount,
                type="bill_payment",
                description=bill.description or f"Bill #{bill.bill_id}",
                source_table="bills",
                source_id=bill.bill_id,
                created_by_user_id=created_by_user_id,
            )
            db.session.add(tx)
            db.session.flush()

            db.session.add(
                BillPayment(
                    bill_id=bill.bill_id,
                    wallet_id=wallet_id,
                    payment_date=payment_date,
                    amount=allocation.wallet_amount,
                    tx_id=tx.tx_id,
                    note=_BULK_PAYMENT_NOTE,
                )
            )

        allocated_total = allocation.total_amount
        if allocated_total >= allocation.remaining:
            bill.status = "paid"
        elif allocated_total > _ZERO:
            bill.status = "partial"

    created_credit = None
    if plan.new_credit_amount > _ZERO:
        if not wallet_id:
            raise ValueError("wallet_required")
        created_credit = VendorCredit(
            vendor_id=vendor.vendor_id,
            wallet_id=wallet_id,
            tx_id=None,
            credit_date=payment_date,
            amount=plan.new_credit_amount,
            remaining_amount=plan.new_credit_amount,
            note=_VENDOR_CREDIT_CREATE_NOTE,
            created_by_user_id=created_by_user_id,
        )
        db.session.add(created_credit)
        db.session.flush()

        tx = WalletTransaction(
            tx_date=payment_date,
            from_wallet_id=wallet_id,
            to_wallet_id=None,
            amount=plan.new_credit_amount,
            type="bill_payment",
            description=f"Kredit vendor {vendor.name}",
            source_table="vendor_credits",
            source_id=created_credit.credit_id,
            created_by_user_id=created_by_user_id,
        )
        db.session.add(tx)
        db.session.flush()
        created_credit.tx_id = tx.tx_id

    return {
        "plan": plan,
        "created_credit": created_credit,
    }


def get_vendor_payment_sessions(vendor_id=None):
    q = (
        db.session.query(
            Bill.vendor_id,
            BillPayment.payment_date,
            BillPayment.wallet_id,
            db.func.sum(BillPayment.amount).label("wallet_total"),
            db.func.count(db.func.distinct(BillPayment.bill_id)).label("bill_count"),
        )
        .join(Bill, BillPayment.bill_id == Bill.bill_id)
        .filter(BillPayment.note == _BULK_PAYMENT_NOTE)
        .group_by(Bill.vendor_id, BillPayment.payment_date, BillPayment.wallet_id)
        .order_by(BillPayment.payment_date.desc())
    )
    if vendor_id is not None:
        q = q.filter(Bill.vendor_id == vendor_id)

    rows = q.all()
    if not rows:
        return []

    vendor_ids = list({r.vendor_id for r in rows})
    wallet_ids = list({r.wallet_id for r in rows})
    vendors = {
        v.vendor_id: v
        for v in db.session.query(Vendor).filter(Vendor.vendor_id.in_(vendor_ids)).all()
    }
    wallets = {
        w.wallet_id: w
        for w in db.session.query(Wallet).filter(Wallet.wallet_id.in_(wallet_ids)).all()
    }

    sessions = []
    for row in rows:
        credit_used = (
            db.session.query(db.func.coalesce(db.func.sum(BillPayment.amount), 0))
            .join(Bill, BillPayment.bill_id == Bill.bill_id)
            .filter(
                Bill.vendor_id == row.vendor_id,
                BillPayment.payment_date == row.payment_date,
                BillPayment.note == _VENDOR_CREDIT_NOTE,
            )
            .scalar()
        ) or _ZERO

        overpayment = (
            db.session.query(VendorCredit)
            .filter(
                VendorCredit.vendor_id == row.vendor_id,
                VendorCredit.credit_date == row.payment_date,
                VendorCredit.wallet_id == row.wallet_id,
                VendorCredit.note == _VENDOR_CREDIT_CREATE_NOTE,
            )
            .first()
        )

        voidable = overpayment is None or overpayment.remaining_amount >= overpayment.amount
        vendor_obj = vendors.get(row.vendor_id)
        wallet_obj = wallets.get(row.wallet_id)

        sessions.append({
            "vendor_id": row.vendor_id,
            "vendor_name": vendor_obj.name if vendor_obj else f"Vendor #{row.vendor_id}",
            "payment_date": row.payment_date,
            "wallet_id": row.wallet_id,
            "wallet_name": wallet_obj.name if wallet_obj else f"Wallet #{row.wallet_id}",
            "wallet_total": Decimal(str(row.wallet_total or 0)),
            "credit_used": Decimal(str(credit_used or 0)),
            "bill_count": row.bill_count,
            "overpayment_credit": overpayment,
            "voidable": voidable,
        })

    return sessions


def void_vendor_bulk_payment_session(*, vendor_id, payment_date, wallet_id):
    overpayment = (
        db.session.query(VendorCredit)
        .filter(
            VendorCredit.vendor_id == vendor_id,
            VendorCredit.credit_date == payment_date,
            VendorCredit.wallet_id == wallet_id,
            VendorCredit.note == _VENDOR_CREDIT_CREATE_NOTE,
        )
        .first()
    )
    if overpayment and overpayment.remaining_amount < overpayment.amount:
        raise ValueError("credit_partially_spent")

    wallet_payments = (
        db.session.query(BillPayment)
        .join(Bill, BillPayment.bill_id == Bill.bill_id)
        .filter(
            Bill.vendor_id == vendor_id,
            BillPayment.payment_date == payment_date,
            BillPayment.wallet_id == wallet_id,
            BillPayment.note == _BULK_PAYMENT_NOTE,
        )
        .all()
    )

    credit_payments = (
        db.session.query(BillPayment)
        .join(Bill, BillPayment.bill_id == Bill.bill_id)
        .filter(
            Bill.vendor_id == vendor_id,
            BillPayment.payment_date == payment_date,
            BillPayment.note == _VENDOR_CREDIT_NOTE,
        )
        .all()
    )

    if not wallet_payments and not credit_payments and not overpayment:
        raise ValueError("session_not_found")

    affected_bill_ids = {p.bill_id for p in wallet_payments + credit_payments}

    for payment in credit_payments:
        if payment.vendor_credit_id:
            lot = db.session.get(VendorCredit, payment.vendor_credit_id)
            if lot:
                lot.remaining_amount = (lot.remaining_amount or _ZERO) + (payment.amount or _ZERO)

    wallet_tx_ids = [p.tx_id for p in wallet_payments if p.tx_id]

    for p in wallet_payments + credit_payments:
        db.session.delete(p)
    db.session.flush()

    for tx_id in wallet_tx_ids:
        tx = db.session.get(WalletTransaction, tx_id)
        if tx:
            db.session.delete(tx)

    if overpayment:
        credit_tx_id = overpayment.tx_id
        db.session.delete(overpayment)
        db.session.flush()
        if credit_tx_id:
            tx = db.session.get(WalletTransaction, credit_tx_id)
            if tx:
                db.session.delete(tx)

    for bill_id in affected_bill_ids:
        bill = db.session.get(Bill, bill_id)
        if not bill:
            continue
        paid_total = (
            db.session.query(db.func.coalesce(db.func.sum(BillPayment.amount), 0))
            .filter(BillPayment.bill_id == bill_id, BillPayment.amount > _ZERO)
            .scalar()
        ) or _ZERO
        if paid_total <= _ZERO:
            bill.status = "unpaid"
        elif paid_total < (bill.amount or _ZERO):
            bill.status = "partial"
