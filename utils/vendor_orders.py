from decimal import Decimal

from sqlalchemy import func

from app import db
from app.models.office.vendors import BillPayment, VendorOrderLine

_ZERO = Decimal("0")


def recalc_vendor_bill_amount(bill):
    total_amount = (
        db.session.query(func.coalesce(func.sum(VendorOrderLine.qty * VendorOrderLine.price), 0))
        .filter(VendorOrderLine.bill_id == bill.bill_id)
        .scalar()
        or _ZERO
    )
    paid_total = (
        db.session.query(func.coalesce(func.sum(BillPayment.amount), 0))
        .filter(
            BillPayment.bill_id == bill.bill_id,
            BillPayment.amount > _ZERO,
        )
        .scalar()
        or _ZERO
    )

    bill.amount = total_amount
    if bill.status != "cancelled":
        if paid_total >= total_amount and total_amount > _ZERO:
            bill.status = "paid"
        elif paid_total > _ZERO:
            bill.status = "partial"
        else:
            bill.status = "unpaid"

    return total_amount, paid_total
