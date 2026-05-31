import datetime

from flask import render_template, request
from flask_login import login_required
from sqlalchemy.orm import selectinload

from app import db
from app.models.office.vendors import Bill, Vendor
from app.models.office.purchases import Category
from app.views.office import bills as office_bills
from . import admin_bp

_ZERO = 0

admin_bp.add_url_rule(
    "/bills",
    view_func=office_bills.bills_index,
    methods=["GET"],
)
admin_bp.add_url_rule(
    "/bills/new",
    view_func=office_bills.bills_new,
    methods=["GET", "POST"],
)
admin_bp.add_url_rule(
    "/bills/<int:bill_id>",
    view_func=office_bills.bills_detail,
    methods=["GET"],
)
admin_bp.add_url_rule(
    "/bills/<int:bill_id>/pay",
    view_func=office_bills.bills_pay,
    methods=["POST"],
)
admin_bp.add_url_rule(
    "/bills/<int:bill_id>/edit",
    view_func=office_bills.bills_edit,
    methods=["GET", "POST"],
)
admin_bp.add_url_rule(
    "/bills/categories",
    view_func=office_bills.bills_categories,
    methods=["GET", "POST"],
)
admin_bp.add_url_rule(
    "/bills/categories/<int:category_id>/edit",
    view_func=office_bills.bills_categories_edit,
    methods=["GET", "POST"],
)


def _paid_total(payments):
    return sum((p.amount or 0) for p in payments if (p.amount or 0) > 0)


@admin_bp.get("/bills/all")
@login_required
def bills_all():
    today = datetime.date.today()
    default_start = today - datetime.timedelta(days=30)

    start_raw = request.args.get("start")
    end_raw = request.args.get("end")
    status_raw = request.args.get("status") or ""
    vendor_raw = request.args.get("vendor_id") or ""
    category_raw = request.args.get("category_id") or ""

    try:
        start_date = datetime.date.fromisoformat(start_raw) if start_raw else default_start
    except ValueError:
        start_date = default_start
    try:
        end_date = datetime.date.fromisoformat(end_raw) if end_raw else today
    except ValueError:
        end_date = today

    query = (
        db.session.query(Bill)
        .options(
            selectinload(Bill.vendor),
            selectinload(Bill.category),
            selectinload(Bill.payments),
            selectinload(Bill.created_by),
        )
        .order_by(Bill.bill_date.desc(), Bill.bill_id.desc())
    )
    if start_date:
        query = query.filter(Bill.bill_date >= start_date)
    if end_date:
        query = query.filter(Bill.bill_date <= end_date)
    if status_raw in {"unpaid", "partial", "paid", "cancelled"}:
        query = query.filter(Bill.status == status_raw)

    if vendor_raw == "none":
        query = query.filter(Bill.vendor_id.is_(None))
    elif vendor_raw:
        try:
            vendor_id = int(vendor_raw)
            query = query.filter(Bill.vendor_id == vendor_id)
        except ValueError:
            vendor_id = None

    if category_raw:
        try:
            category_id = int(category_raw)
            query = query.filter(Bill.category_id == category_id)
        except ValueError:
            category_id = None

    bills = query.all()

    rows = []
    total_amount = _ZERO
    total_paid = _ZERO
    total_remaining = _ZERO
    for bill in bills:
        paid_total = _paid_total(bill.payments)
        remaining = (bill.amount or 0) - paid_total
        if remaining < 0:
            remaining = 0
        total_amount += bill.amount or 0
        total_paid += paid_total
        total_remaining += remaining
        rows.append(
            {
                "bill": bill,
                "paid_total": paid_total,
                "remaining": remaining,
            }
        )

    vendors = db.session.query(Vendor).order_by(Vendor.name.asc()).all()
    categories = (
        db.session.query(Category)
        .filter(Category.scope == "bill")
        .order_by(Category.name.asc())
        .all()
    )

    return render_template(
        "admin/bills/all.html",
        rows=rows,
        vendors=vendors,
        categories=categories,
        start_date=start_date,
        end_date=end_date,
        status=status_raw,
        vendor_id=vendor_raw,
        category_id=category_raw,
        total_amount=total_amount,
        total_paid=total_paid,
        total_remaining=total_remaining,
    )
