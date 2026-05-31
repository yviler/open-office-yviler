import datetime as dt
from decimal import Decimal

from flask import render_template, request
from flask_login import login_required
from sqlalchemy import func

from app import db
from app.models.office.vendors import Bill, Vendor, BillPayment
from app.models.office.wallets import Wallet, WalletTransaction
from app.models.office.approvals import ApprovalRequest
from utils.db.employees import get_employee_loan_summary
from utils.db.reports import (
    get_pos_gross_daily,
    get_wallet_expense_daily,
    get_cashier_expense_daily,
    get_expense_breakdown,
    get_pos_gross_for_date,
    get_wallet_expenses_for_date,
    get_cashier_expenses_for_date,
    get_pos_outstanding_total,
)
from . import admin_bp


def _parse_date_range():
    today = dt.date.today()
    default_start = today.replace(day=1)

    start_raw = request.args.get("start")
    end_raw = request.args.get("end")

    if start_raw:
        try:
            start_date = dt.date.fromisoformat(start_raw)
        except ValueError:
            start_date = default_start
    else:
        start_date = default_start

    if end_raw:
        try:
            end_date = dt.date.fromisoformat(end_raw)
        except ValueError:
            end_date = today
    else:
        end_date = today

    if end_date < start_date:
        start_date, end_date = end_date, start_date

    return start_date, end_date, today


@admin_bp.get("/reports/cashflow")
@login_required
def cashflow_report():
    start_date, end_date, today = _parse_date_range()

    income_rows = get_pos_gross_daily(start_date, end_date)
    expense_rows = get_wallet_expense_daily(start_date, end_date)
    cashier_rows = get_cashier_expense_daily(start_date, end_date)
    expense_map = {row["date"]: row["expense"] for row in expense_rows}
    cashier_map = {row["date"]: row["expense"] for row in cashier_rows}
    breakdown_rows = get_expense_breakdown(start_date, end_date)

    daily = []
    total_income = 0
    total_expense = 0
    for row in income_rows:
        day = row["date"]
        income = row["income"]
        wallet_expense = expense_map.get(day, 0)
        cashier_expense = cashier_map.get(day, 0)
        expense = wallet_expense + cashier_expense
        net = income - expense
        daily.append(
            {
                "date": day,
                "income": income,
                "expense": expense,
                "wallet_expense": wallet_expense,
                "cashier_expense": cashier_expense,
                "net": net,
            }
        )
        total_income += income
        total_expense += expense

    breakdown_total = sum(row["amount"] for row in breakdown_rows)
    breakdown = []
    for row in breakdown_rows:
        amount = row["amount"]
        percent = 0.0
        if breakdown_total > 0:
            percent = round(float(amount / breakdown_total * 100), 1)
        breakdown.append(
            {
                "label": row["label"],
                "amount": amount,
                "percent": percent,
            }
        )

    summary = {
        "start_date": start_date,
        "end_date": end_date,
        "income": total_income,
        "expense": total_expense,
        "net": total_income - total_expense,
    }

    return render_template(
        "admin/reports/cashflow.html",
        daily=daily,
        breakdown=breakdown,
        breakdown_total=breakdown_total,
        summary=summary,
        start_date=start_date,
        end_date=end_date,
        today=today,
    )


@admin_bp.get("/reports/cashflow/<date>")
@login_required
def cashflow_day_report(date):
    try:
        target_date = dt.date.fromisoformat(date)
    except ValueError:
        target_date = dt.date.today()

    income = get_pos_gross_for_date(target_date)
    expenses = get_wallet_expenses_for_date(target_date)
    cashier_expenses = get_cashier_expenses_for_date(target_date)
    wallet_total = sum(row["amount"] for row in expenses)
    cashier_total = sum(row["amount"] for row in cashier_expenses)
    total_expense = wallet_total + cashier_total
    net = income - total_expense

    return render_template(
        "admin/reports/cashflow_day.html",
        target_date=target_date,
        income=income,
        expenses=expenses,
        cashier_expenses=cashier_expenses,
        wallet_total=wallet_total,
        cashier_total=cashier_total,
        total_expense=total_expense,
        net=net,
        carryover_prefix="carryover_from:",
    )


@admin_bp.get("/reports/owner")
@login_required
def owner_report():
    start_date, end_date, today = _parse_date_range()
    days = (end_date - start_date).days + 1
    if days <= 0:
        days = 1

    income_rows = get_pos_gross_daily(start_date, end_date)
    expense_rows = get_wallet_expense_daily(start_date, end_date)
    cashier_rows = get_cashier_expense_daily(start_date, end_date)

    total_income = sum(row["income"] for row in income_rows) if income_rows else Decimal("0")
    wallet_expense_total = sum(row["expense"] for row in expense_rows) if expense_rows else Decimal("0")
    cashier_expense_total = sum(row["expense"] for row in cashier_rows) if cashier_rows else Decimal("0")
    total_expense = wallet_expense_total + cashier_expense_total
    net = total_income - total_expense

    income_avg = total_income / days
    expense_avg = total_expense / days

    income_best = None
    if income_rows:
        income_best = max(income_rows, key=lambda row: row["income"])

    expense_map = {}
    for row in expense_rows:
        expense_map[row["date"]] = expense_map.get(row["date"], Decimal("0")) + row["expense"]
    for row in cashier_rows:
        expense_map[row["date"]] = expense_map.get(row["date"], Decimal("0")) + row["expense"]
    expense_worst = None
    if expense_map:
        expense_worst = max(expense_map.items(), key=lambda item: item[1])

    breakdown_rows = get_expense_breakdown(start_date, end_date)
    breakdown_total = sum(row["amount"] for row in breakdown_rows) if breakdown_rows else Decimal("0")
    breakdown = []
    for row in breakdown_rows[:5]:
        amount = row["amount"]
        percent = 0.0
        if breakdown_total > 0:
            percent = round(float(amount / breakdown_total * 100), 1)
        breakdown.append(
            {
                "label": row["label"],
                "amount": amount,
                "percent": percent,
            }
        )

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
    total_cash = Decimal("0")
    for w in wallets:
        balance = Decimal(w.inflow or 0) - Decimal(w.outflow or 0)
        if balance != 0:
            wallet_balances.append({"name": w.name, "kind": w.kind, "balance": balance})
        total_cash += balance
    wallet_balances.sort(key=lambda row: row["balance"], reverse=True)
    wallet_top = wallet_balances[:6]

    paid_subq = (
        db.session.query(
            BillPayment.bill_id.label("bill_id"),
            func.coalesce(func.sum(BillPayment.amount), 0).label("paid_total"),
        )
        .filter(BillPayment.amount > 0)
        .group_by(BillPayment.bill_id)
        .subquery()
    )
    bill_rows = (
        db.session.query(
            Bill.bill_id,
            Bill.vendor_id,
            func.coalesce(Bill.amount, 0).label("amount"),
            func.coalesce(paid_subq.c.paid_total, 0).label("paid_total"),
        )
        .outerjoin(paid_subq, paid_subq.c.bill_id == Bill.bill_id)
        .filter(Bill.status.in_(["unpaid", "partial"]))
        .all()
    )
    total_outstanding = Decimal("0")
    total_outstanding_vendor = Decimal("0")
    total_outstanding_non_vendor = Decimal("0")
    for row in bill_rows:
        remaining = Decimal(row.amount or 0) - Decimal(row.paid_total or 0)
        if remaining <= 0:
            continue
        total_outstanding += remaining
        if row.vendor_id:
            total_outstanding_vendor += remaining
        else:
            total_outstanding_non_vendor += remaining

    reimburse_total = (
        db.session.query(func.coalesce(func.sum(BillPayment.amount), 0))
        .join(Bill, Bill.bill_id == BillPayment.bill_id)
        .filter(BillPayment.note.like("needs_reimburse%"))
        .filter(BillPayment.amount > 0)
        .filter(BillPayment.reimbursed_at.is_(None))
        .filter(Bill.status != "cancelled")
        .scalar()
        or 0
    )

    approvals_pending = (
        db.session.query(func.count(ApprovalRequest.request_id))
        .filter(ApprovalRequest.status == "pending")
        .scalar()
        or 0
    )

    loan_summary = get_employee_loan_summary()

    trend_days = min(days, 7)
    if trend_days <= 0:
        trend_days = 1
    prev_end = start_date - dt.timedelta(days=1)
    prev_start = prev_end - dt.timedelta(days=trend_days - 1)
    prev_income_rows = get_pos_gross_daily(prev_start, prev_end)
    prev_expense_rows = get_wallet_expense_daily(prev_start, prev_end)
    prev_cashier_rows = get_cashier_expense_daily(prev_start, prev_end)
    prev_income_total = sum(row["income"] for row in prev_income_rows) if prev_income_rows else Decimal("0")
    prev_expense_total = (
        sum(row["expense"] for row in prev_expense_rows) if prev_expense_rows else Decimal("0")
    ) + (
        sum(row["expense"] for row in prev_cashier_rows) if prev_cashier_rows else Decimal("0")
    )
    income_trend = None
    expense_trend = None
    if prev_income_total > 0:
        income_trend = ((total_income - prev_income_total) / prev_income_total) * 100
    if prev_expense_total > 0:
        expense_trend = ((total_expense - prev_expense_total) / prev_expense_total) * 100

    summary = {
        "start_date": start_date,
        "end_date": end_date,
        "income": total_income,
        "expense": total_expense,
        "net": net,
        "income_avg": income_avg,
        "expense_avg": expense_avg,
        "wallet_expense": wallet_expense_total,
        "cashier_expense": cashier_expense_total,
        "days": days,
    }

    highlights = [
        {
            "label": "Pendapatan bersih periode ini",
            "value": net,
            "kind": "money",
        },
        {
            "label": "Rata-rata pendapatan harian",
            "value": income_avg,
            "kind": "money",
        },
        {
            "label": "Rata-rata biaya harian",
            "value": expense_avg,
            "kind": "money",
        },
    ]
    if income_best:
        highlights.append(
            {
                "label": "Hari penjualan terbaik",
                "value": income_best["date"],
                "note": income_best["income"],
                "kind": "date_money",
            }
        )
    if expense_worst:
        highlights.append(
            {
                "label": "Hari biaya tertinggi",
                "value": expense_worst[0],
                "note": expense_worst[1],
                "kind": "date_money",
            }
        )

    today_income = get_pos_gross_for_date(today)
    today_outstanding_income = get_pos_outstanding_total()
    today_wallet_expenses = get_wallet_expenses_for_date(today)
    today_cashier_expenses = get_cashier_expenses_for_date(today)
    today_wallet_total = sum(row["amount"] for row in today_wallet_expenses)
    today_cashier_total = sum(row["amount"] for row in today_cashier_expenses)
    today_expense_total = today_wallet_total + today_cashier_total
    today_net = today_income + today_outstanding_income - today_expense_total

    today_items = []
    for row in today_wallet_expenses:
        today_items.append(
            {
                "label": row.get("description") or row.get("type") or "Transaksi dompet",
                "source": row.get("from_wallet_name") or "-",
                "amount": row.get("amount") or 0,
            }
        )
    for row in today_cashier_expenses:
        today_items.append(
            {
                "label": row.get("item_name") or "Kasir",
                "source": row.get("created_by") or "Kasir",
                "amount": row.get("amount") or 0,
            }
        )
    today_items.sort(key=lambda item: item["amount"], reverse=True)
    today_items = today_items[:6]


    income_map = {row["date"]: row["income"] for row in income_rows}
    trend_points = []
    trend_max = 0.0
    for i in range(days):
        day = start_date + dt.timedelta(days=i)
        income = income_map.get(day, Decimal("0"))
        expense = expense_map.get(day, Decimal("0"))
        income_val = float(income or 0)
        expense_val = float(expense or 0)
        trend_points.append(
            {
                "date": day,
                "income": income,
                "expense": expense,
                "income_value": income_val,
                "expense_value": expense_val,
            }
        )
        trend_max = max(trend_max, income_val, expense_val)
    if trend_max <= 0:
        trend_max = 1.0
    trend_has_data = any(
        point["income_value"] > 0 or point["expense_value"] > 0 for point in trend_points
    )

    return render_template(
        "admin/reports/report.html",
        summary=summary,
        highlights=highlights,
        breakdown=breakdown,
        breakdown_total=breakdown_total,
        wallet_top=wallet_top,
        total_cash=total_cash,
        outstanding_total=total_outstanding,
        outstanding_non_vendor=total_outstanding_non_vendor,
        outstanding_vendor=total_outstanding_vendor,
        reimburse_total=reimburse_total,
        approvals_pending=approvals_pending,
        loan_summary=loan_summary,
        income_trend=income_trend,
        expense_trend=expense_trend,
        today_income=today_income,
        today_wallet_total=today_wallet_total,
        today_cashier_total=today_cashier_total,
        today_expense_total=today_expense_total,
        today_net=today_net,
        today_items=today_items,
        today_outstanding_income=today_outstanding_income,
        trend_points=trend_points,
        trend_max=trend_max,
        trend_has_data=trend_has_data,
        trend_count=len(trend_points),
        trend_start_label=start_date,
        trend_end_label=end_date,
        start_date=start_date,
        end_date=end_date,
        today=today,
    )
