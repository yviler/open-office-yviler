from flask import render_template, request, flash, redirect, url_for
import datetime as dt
from sqlalchemy import func
from app import db
from app.models.office.approvals import ApprovalRequest
from app.models.office.purchases import Purchase, PurchaseLine
from app.views.office import pasar as office_pasar
from . import admin_bp
from flask_login import login_required, current_user
from utils.db.pasar import getMarketRow
from utils.purchase_days import day_key as purchase_day_key

admin_bp.add_url_rule(
    "/pasar/day/<date>/update",
    view_func=office_pasar.pasar_day_update,
    methods=["POST"],
)
admin_bp.add_url_rule(
    "/pasar/day/<date>/cancel",
    view_func=office_pasar.pasar_day_cancel,
    methods=["POST"],
)

@admin_bp.route("/pasar", methods=["GET"])
@login_required
def pasar_dashboard():
    """
    Admin dashboard for Pasar:
      - Filter by date range
      - Show total belanja per hari
    """
    # Default: last 30 days
    today = dt.date.today()
    default_start = today - dt.timedelta(days=30)
    default_end = today

    start_str = request.args.get("start")
    end_str = request.args.get("end")

    if start_str:
        try:
            start_date = dt.datetime.strptime(start_str, "%Y-%m-%d").date()
        except ValueError:
            start_date = default_start
    else:
        start_date = default_start

    if end_str:
        try:
            end_date = dt.datetime.strptime(end_str, "%Y-%m-%d").date()
        except ValueError:
            end_date = default_end
    else:
        end_date = default_end

    # Query daily totals
    rows = (
        db.session.query(
            Purchase.date,
            func.sum(PurchaseLine.qty * PurchaseLine.price).label("total"),
        )
        .join(PurchaseLine, PurchaseLine.purchase_id == Purchase.purchase_id)
        .filter(Purchase.source == "market")
        .filter(Purchase.is_draft.is_(False))
        .filter(Purchase.date >= start_date, Purchase.date <= end_date)
        .group_by(Purchase.date)
        .order_by(Purchase.date.desc())
        .all()
    )

    total_spend = sum(float(r.total or 0) for r in rows)
    day_count = len(rows)

    # Convert to simple list of dicts for the template
    daily = [{"date": r.date, "total": float(r.total or 0)} for r in rows]
    chart_daily = [
        {"date": r.date.isoformat(), "total": float(r.total or 0)} for r in rows
    ]

    return render_template(
        "admin/pasar/dashboard.html",
        start_date=start_date,
        end_date=end_date,
        total_spend=total_spend,
        day_count=day_count,
        daily=daily,
        chart_daily=chart_daily,
    )
    
@admin_bp.get("/pasar/day/<date>")
@login_required
def pasar_day(date):
    try:
        parsed_date = dt.date.fromisoformat(date)
    except ValueError:
        flash("Format tanggal tidak valid.")
        return redirect(url_for("admin.pasar_dashboard"))

    rows = getMarketRow(parsed_date)

    day_pending = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "pasar_day",
            ApprovalRequest.entity_id == purchase_day_key(parsed_date),
            ApprovalRequest.status == "pending",
        )
        .first()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}

    return render_template(
        "admin/pasar/day.html",
        rows=rows,
        view_date=parsed_date,
        day_pending=day_pending,
        is_privileged=is_privileged,
    )
