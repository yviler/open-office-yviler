from flask import render_template
from flask_login import login_required
import datetime as dt
from sqlalchemy import func, text
from utils.db.wallet import getWalletBalance, getWalletIdByName
from app import db
from app.models.office.purchases import Purchase, PurchaseLine
from app.models.office.employees import Employee, EmployeeLoan, PayrollRun
from . import office_bp

def get_latest_cycle_status():
    """
    Ambil 1 baris terakhir dari view office.v_cycle_budget_status_plus
    (kalau belum ada budget cycle, hasilnya None).
    """
    sql = text("""
        SELECT cycle_id,
               start_date,
               end_date,
               opening_carryover,
               budget_amount,
               adjustments,
               market_spend,
               remaining
        FROM office.v_cycle_budget_status_plus
        ORDER BY start_date DESC
        LIMIT 1
    """)
    row = db.session.execute(sql).mappings().first()
    return row

@office_bp.route("/dashboard", methods=["GET"])
@login_required
def office_dashboard():
    """
    Dashboard utama Office:
      - Ringkasan singkat budget pasar
      - Link ke modul Office (Pasar, dsb)
    """
    today = dt.date.today()
    latest_cycle = get_latest_cycle_status()
    office_wallet_id = getWalletIdByName("Office")
    remaining_budget = getWalletBalance(office_wallet_id) if office_wallet_id else 0

    last_pasar = (
        db.session.query(
            Purchase.date,
            func.sum(PurchaseLine.qty * PurchaseLine.price).label("total"),
        )
        .join(PurchaseLine, PurchaseLine.purchase_id == Purchase.purchase_id)
        .filter(Purchase.source == "market")
        .filter(Purchase.is_draft.is_(False))
        .group_by(Purchase.date)
        .order_by(Purchase.date.desc())
        .first()
    )

    unpaid_total = db.session.execute(
        text(
            """
            SELECT COALESCE(SUM(amount), 0)
            FROM office.bills
            WHERE status = 'unpaid'
              AND vendor_id IS NULL
            """
        )
    ).scalar() or 0
    partial_remaining = db.session.execute(
        text(
            """
            SELECT COALESCE(SUM(t.remaining), 0)
            FROM (
                SELECT
                    b.bill_id,
                    GREATEST(b.amount - COALESCE(SUM(bp.amount), 0), 0) AS remaining
                FROM office.bills b
                LEFT JOIN office.bill_payments bp
                    ON bp.bill_id = b.bill_id
                WHERE b.status = 'partial'
                  AND b.vendor_id IS NULL
                GROUP BY b.bill_id, b.amount
            ) t
            """
        )
    ).scalar() or 0
    open_bills = db.session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM office.bills
            WHERE status IN ('unpaid', 'partial')
              AND vendor_id IS NULL
            """
        )
    ).scalar() or 0
    total_unpaid = (unpaid_total or 0) + (partial_remaining or 0)

    active_employees = (
        db.session.query(func.count(Employee.employee_id))
        .filter(Employee.is_active.is_(True))
        .scalar()
        or 0
    )
    active_loans = (
        db.session.query(func.count(EmployeeLoan.loan_id))
        .filter(EmployeeLoan.status == "active")
        .scalar()
        or 0
    )
    latest_payroll = (
        db.session.query(PayrollRun)
        .order_by(PayrollRun.run_date.desc())
        .first()
    )

    return render_template(
        "office/dashboard.html",
        today=today,
        latest_cycle=latest_cycle,
        remaining_budget=remaining_budget,
        last_pasar=last_pasar,
        open_bills=open_bills,
        total_unpaid=total_unpaid,
        active_employees=active_employees,
        active_loans=active_loans,
        latest_payroll=latest_payroll,
    )
