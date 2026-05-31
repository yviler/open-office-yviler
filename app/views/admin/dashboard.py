import datetime as dt
from flask import render_template
from sqlalchemy import func
from flask_login import login_required
from app import db
from app.models.office.wallets import Wallet, WalletTransaction
from app.models.office.vendors import Bill
from utils.db.reports import (
    get_pos_gross_daily,
    get_wallet_expense_daily,
    get_cashier_expense_daily,
)
from . import admin_bp

@admin_bp.route("/dashboard", methods=["GET"])
@login_required
def admin_dashboard():
    today = dt.date.today()
    month_start = today.replace(day=1)
    month_end = today

    inflow_q = (
        db.session.query(
            WalletTransaction.to_wallet_id.label("wallet_id"),
            func.coalesce(func.sum(WalletTransaction.amount), 0).label("inflow"),
        )
        .group_by(WalletTransaction.to_wallet_id)
        .subquery()
    )

    outflow_q = (
        db.session.query(
            WalletTransaction.from_wallet_id.label("wallet_id"),
            func.coalesce(func.sum(WalletTransaction.amount), 0).label("outflow"),
        )
        .group_by(WalletTransaction.from_wallet_id)
        .subquery()
    )

    wallets = (
        db.session.query(
            Wallet.wallet_id,
            Wallet.name,
            Wallet.kind,
            func.coalesce(inflow_q.c.inflow, 0).label("inflow"),
            func.coalesce(outflow_q.c.outflow, 0).label("outflow"),
        )
        .outerjoin(inflow_q, inflow_q.c.wallet_id == Wallet.wallet_id)
        .outerjoin(outflow_q, outflow_q.c.wallet_id == Wallet.wallet_id)
        .filter(Wallet.track_balance.is_(True))
        .order_by(Wallet.name)
        .all()
    )

    wallet_balances = []
    for w in wallets:
        balance = float((w.inflow or 0) - (w.outflow or 0))
        wallet_balances.append({"name": w.name, "kind": w.kind, "balance": balance})

    income_rows = get_pos_gross_daily(month_start, month_end)
    expense_rows = get_wallet_expense_daily(month_start, month_end)
    cashier_rows = get_cashier_expense_daily(month_start, month_end)
    income_total = sum(row["income"] for row in income_rows)
    expense_total = sum(row["expense"] for row in expense_rows) + sum(
        row["expense"] for row in cashier_rows
    )
    income_spend = {
        "period": f"{month_start:%d %b} - {month_end:%d %b}",
        "income": income_total,
        "spend": expense_total,
    }

    # Upcoming unpaid/partial bills
    upcoming_bills = (
        db.session.query(Bill)
        .filter(Bill.status.in_(["unpaid", "partial"]))
        .order_by(Bill.due_date.asc().nulls_last(), Bill.bill_date.asc())
        .limit(5)
        .all()
    )

    return render_template(
        "admin/dashboard.html",
        wallet_balances=wallet_balances,
        income_spend=income_spend,
        upcoming_bills=upcoming_bills,
    )
