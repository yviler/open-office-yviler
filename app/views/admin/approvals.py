import datetime
import logging
from decimal import Decimal, InvalidOperation

from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from sqlalchemy.orm import selectinload
from sqlalchemy import func, or_, text

from app import db
from app.models.office.approvals import ApprovalRequest
from app.models.office.employees import EmployeeLoan, Employee, EmployeeLoanPayment
from app.models.office.purchases import Purchase, PurchaseLine
from app.models.office.vendors import Bill, VendorOrderLine
from app.models.office.wallets import WalletTransaction
from utils.db.cashier import CARRYOVER_NOTE_PREFIX
from utils.input_parsers import normalize_decimal, normalize_money
from utils.vendor_orders import recalc_vendor_bill_amount
from utils.bill_refunds import create_bill_refunds
from utils.purchase_days import day_from_key, move_purchase_day, cancel_purchase_day
from . import admin_bp

_ZERO = Decimal("0")
logger = logging.getLogger(__name__)


def _require_approver():
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses approval hanya untuk admin/manager.")
        return False
    return True


def _apply_bill_request(req: ApprovalRequest, *, acted_by_user_id: int | None):
    bill = (
        db.session.query(Bill)
        .options(selectinload(Bill.payments))
        .filter(Bill.bill_id == req.entity_id)
        .first()
    )
    if not bill:
        raise ValueError("bill_missing")

    new_data = req.new_data or {}
    description = (new_data.get("description") or "").strip() or None
    bill_date_raw = new_data.get("bill_date")
    amount_raw = new_data.get("amount")
    category_id = new_data.get("category_id")

    try:
        bill_date = datetime.date.fromisoformat(bill_date_raw)
    except (TypeError, ValueError):
        raise ValueError("bill_date_invalid")

    try:
        amount = Decimal(normalize_money(amount_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("amount_invalid")

    paid_total = sum(
        (p.amount or _ZERO) for p in bill.payments if (p.amount or _ZERO) > _ZERO
    )

    bill.description = description
    bill.bill_date = bill_date
    bill.amount = amount
    bill.category_id = category_id

    if req.action == "cancel":
        if bill.status != "cancelled":
            create_bill_refunds(
                bill,
                refund_date=datetime.date.today(),
                created_by_user_id=acted_by_user_id,
                description=f"Refund pembatalan bill {bill.bill_id}",
            )
        bill.status = "cancelled"
    elif bill.status == "paid" and paid_total < amount:
        bill.status = "partial"


def _apply_cashier_line_request(req: ApprovalRequest):
    line = (
        db.session.query(PurchaseLine)
        .join(Purchase, Purchase.purchase_id == PurchaseLine.purchase_id)
        .filter(
            PurchaseLine.line_id == req.entity_id,
            Purchase.source == "cashier",
        )
        .first()
    )
    if not line:
        raise ValueError("cashier_line_missing")

    new_data = req.new_data or {}
    title = (new_data.get("title") or "").strip()
    description = (new_data.get("description") or "").strip() or None
    amount_raw = new_data.get("amount")

    if not title:
        raise ValueError("cashier_title_invalid")
    try:
        amount = Decimal(normalize_money(amount_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("cashier_amount_invalid")
    if amount <= _ZERO:
        raise ValueError("cashier_amount_invalid")

    line.item_name = title
    line.note = description
    line.price = amount
    line.qty = 1

    total_amount = (
        db.session.query(
            func.coalesce(func.sum(PurchaseLine.qty * PurchaseLine.price), 0)
        )
        .filter(PurchaseLine.purchase_id == line.purchase_id)
        .filter(
            or_(
                PurchaseLine.note.is_(None),
                ~PurchaseLine.note.like(f"%s%%" % CARRYOVER_NOTE_PREFIX),
            )
        )
        .scalar()
        or _ZERO
    )
    tx = (
        db.session.query(WalletTransaction)
        .filter(
            WalletTransaction.source_table == "purchases",
            WalletTransaction.source_id == line.purchase_id,
            WalletTransaction.type == "cashier_expense",
        )
        .first()
    )
    if tx:
        tx.amount = total_amount


def _apply_purchase_day_request(
    req: ApprovalRequest,
    *,
    source: str,
    tx_type: str,
    refund_type: str,
    label: str,
    acted_by_user_id: int | None,
):
    old_data = req.old_data or {}
    new_data = req.new_data or {}

    try:
        old_date = datetime.date.fromisoformat(old_data.get("date") or "")
    except (TypeError, ValueError):
        try:
            old_date = day_from_key(req.entity_id)
        except Exception:
            raise ValueError("purchase_day_date_invalid")

    if req.action == "date_change":
        new_date_raw = new_data.get("date")
        if not new_date_raw:
            raise ValueError("purchase_day_date_invalid")
        try:
            new_date = datetime.date.fromisoformat(new_date_raw)
        except (TypeError, ValueError):
            raise ValueError("purchase_day_date_invalid")

        move_purchase_day(
            source=source,
            old_date=old_date,
            new_date=new_date,
            tx_type=tx_type,
        )
        return

    if req.action == "cancel":
        cancel_purchase_day(
            source=source,
            day=old_date,
            tx_type=tx_type,
            refund_type=refund_type,
            refund_description=f"Refund pembatalan {label} {old_date.isoformat()}",
            acted_by_user_id=acted_by_user_id,
            refund_date=datetime.date.today(),
        )
        return

    raise ValueError("purchase_day_action_invalid")


def _apply_vendor_order_line_request(req: ApprovalRequest):
    line = (
        db.session.query(VendorOrderLine)
        .filter(VendorOrderLine.line_id == req.entity_id)
        .first()
    )
    if not line:
        raise ValueError("vendor_order_line_missing")

    bill = (
        db.session.query(Bill)
        .filter(Bill.bill_id == line.bill_id)
        .first()
    )
    if not bill:
        raise ValueError("bill_missing")
    if bill.status == "cancelled":
        raise ValueError("bill_cancelled")

    new_data = req.new_data or {}
    item_name = (new_data.get("item_name") or "").strip()
    unit = (new_data.get("unit") or "").strip() or None
    qty_raw = new_data.get("qty")
    price_raw = new_data.get("price")
    note = (new_data.get("note") or "").strip() or None

    if not item_name:
        raise ValueError("vendor_line_item_invalid")
    try:
        qty = Decimal(normalize_decimal(qty_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("vendor_line_qty_invalid")
    if qty <= _ZERO:
        raise ValueError("vendor_line_qty_invalid")
    try:
        price = Decimal(normalize_money(price_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("vendor_line_price_invalid")
    if price <= _ZERO:
        raise ValueError("vendor_line_price_invalid")

    line.item_name = item_name
    line.unit = unit
    line.qty = qty
    line.price = price
    line.note = note

    recalc_vendor_bill_amount(bill)


def _apply_employee_loan_monthly_request(req: ApprovalRequest):
    loan = (
        db.session.query(EmployeeLoan)
        .filter(EmployeeLoan.loan_id == req.entity_id)
        .first()
    )
    if not loan:
        raise ValueError("loan_missing")

    new_data = req.new_data or {}
    monthly_raw = new_data.get("monthly_deduction")
    try:
        monthly_deduction = Decimal(normalize_money(monthly_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("loan_monthly_invalid")
    if monthly_deduction < _ZERO:
        raise ValueError("loan_monthly_invalid")

    loan.monthly_deduction = monthly_deduction


def _apply_employee_loan_balance_adjustment_request(req: ApprovalRequest):
    loan = (
        db.session.query(EmployeeLoan)
        .options(selectinload(EmployeeLoan.payments))
        .filter(EmployeeLoan.loan_id == req.entity_id)
        .first()
    )
    if not loan:
        raise ValueError("loan_missing")

    new_data = req.new_data or {}
    remaining_raw = new_data.get("remaining_balance")
    try:
        requested_remaining = Decimal(normalize_money(remaining_raw) or "")
    except (TypeError, InvalidOperation):
        raise ValueError("loan_balance_invalid")
    if requested_remaining < _ZERO:
        raise ValueError("loan_balance_invalid")

    current_paid = sum(
        (payment.amount or _ZERO) for payment in loan.payments if (payment.amount or _ZERO) > _ZERO
    )
    current_principal = loan.principal or _ZERO
    current_remaining = max(current_principal - current_paid, _ZERO)
    adjustment_delta = requested_remaining - current_remaining

    if adjustment_delta > _ZERO:
        loan.principal = current_principal + adjustment_delta
        if loan.status == "closed":
            loan.status = "active"
    elif adjustment_delta < _ZERO:
        db.session.add(
            EmployeeLoanPayment(
                loan_id=loan.loan_id,
                payment_date=datetime.date.today(),
                amount=abs(adjustment_delta),
                via_salary=False,
                wallet_id=None,
                tx_id=None,
                note=new_data.get("note") or "Penyesuaian saldo hutang",
            )
        )

    updated_remaining = max((loan.principal or _ZERO) - (current_paid + (abs(adjustment_delta) if adjustment_delta < _ZERO else _ZERO)), _ZERO)
    loan.status = "closed" if updated_remaining <= _ZERO else "active"


def _apply_employee_attendance_monthly_change_request(req: ApprovalRequest):
    new_data = req.new_data or {}
    period_raw = (new_data.get("period") or "").strip()
    if not period_raw:
        raise ValueError("attendance_period_invalid")
    try:
        period_start = (
            datetime.date.fromisoformat(f"{period_raw}-01")
            if len(period_raw) == 7
            else datetime.date.fromisoformat(period_raw).replace(day=1)
        )
    except ValueError:
        raise ValueError("attendance_period_invalid")

    try:
        days_in_month = int(new_data.get("days_in_month"))
    except (TypeError, ValueError):
        raise ValueError("attendance_days_invalid")
    if days_in_month <= 0:
        raise ValueError("attendance_days_invalid")

    rows = new_data.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("attendance_rows_invalid")

    period_note = (new_data.get("note") or "").strip() or None
    acted_by_user_id = getattr(current_user, "user_id", None)

    db.session.execute(
        text(
            """
            INSERT INTO office.employee_attendance_periods
                (period_start, days_in_month, note, status, submitted_at, submitted_by_user_id, created_by_user_id, updated_by_user_id)
            VALUES
                (:period_start, :days_in_month, :note, 'submitted', now(), :acted_by_user_id, :acted_by_user_id, :acted_by_user_id)
            ON CONFLICT (period_start) DO UPDATE
            SET days_in_month = EXCLUDED.days_in_month,
                note = EXCLUDED.note,
                status = 'submitted',
                updated_at = now(),
                updated_by_user_id = EXCLUDED.updated_by_user_id
            """
        ),
        {
            "period_start": period_start,
            "days_in_month": days_in_month,
            "note": period_note,
            "acted_by_user_id": acted_by_user_id,
        },
    )

    for row in rows:
        try:
            employee_id = int(row.get("employee_id"))
            present_count = int(row.get("present_count"))
            cuti_count = int(row.get("cuti_count"))
            izin_count = int(row.get("izin_count"))
            sick_count = int(row.get("sick_count"))
            absent_count = int(row.get("absent_count"))
            loan_deduction_override = Decimal(
                normalize_money(row.get("loan_deduction_override")) or ""
            )
        except (TypeError, ValueError, InvalidOperation):
            raise ValueError("attendance_rows_invalid")

        if min(present_count, cuti_count, izin_count, sick_count, absent_count) < 0:
            raise ValueError("attendance_rows_invalid")
        if (present_count + cuti_count + izin_count + sick_count + absent_count) != days_in_month:
            raise ValueError("attendance_rows_invalid")
        if loan_deduction_override < _ZERO:
            raise ValueError("attendance_rows_invalid")

        db.session.execute(
            text(
                """
                INSERT INTO office.employee_attendance_monthly
                    (employee_id, period_start, present_count, cuti_count, izin_count,
                     sick_count, absent_count, note, loan_deduction_override, updated_by_user_id)
                VALUES
                    (:employee_id, :period_start, :present_count, :cuti_count, :izin_count,
                     :sick_count, :absent_count, :note, :loan_deduction_override, :updated_by_user_id)
                ON CONFLICT (employee_id, period_start) DO UPDATE
                SET present_count = EXCLUDED.present_count,
                    cuti_count = EXCLUDED.cuti_count,
                    izin_count = EXCLUDED.izin_count,
                    sick_count = EXCLUDED.sick_count,
                    absent_count = EXCLUDED.absent_count,
                    note = EXCLUDED.note,
                    loan_deduction_override = EXCLUDED.loan_deduction_override,
                    updated_at = now(),
                    updated_by_user_id = EXCLUDED.updated_by_user_id
                """
            ),
            {
                "employee_id": employee_id,
                "period_start": period_start,
                "present_count": present_count,
                "cuti_count": cuti_count,
                "izin_count": izin_count,
                "sick_count": sick_count,
                "absent_count": absent_count,
                "note": (row.get("note") or "").strip() or None,
                "loan_deduction_override": loan_deduction_override,
                "updated_by_user_id": acted_by_user_id,
            },
        )


@admin_bp.get("/approvals")
@login_required
def approvals_dashboard():
    if not _require_approver():
        return redirect(url_for("admin.admin_dashboard"))

    pending = (
        db.session.query(ApprovalRequest)
        .options(
            selectinload(ApprovalRequest.requested_by),
            selectinload(ApprovalRequest.reviewed_by),
        )
        .filter(ApprovalRequest.status == "pending")
        .order_by(ApprovalRequest.requested_at.desc())
        .all()
    )
    loan_ids = [
        req.entity_id
        for req in pending
        if req.entity_type in {"employee_loan_monthly", "employee_loan_balance_adjustment"}
    ]
    if loan_ids:
        loan_rows = (
            db.session.query(EmployeeLoan.loan_id, Employee.full_name)
            .join(Employee, Employee.employee_id == EmployeeLoan.employee_id)
            .filter(EmployeeLoan.loan_id.in_(loan_ids))
            .all()
        )
        loan_name_map = {row.loan_id: row.full_name for row in loan_rows}
        for req in pending:
            if req.entity_type in {"employee_loan_monthly", "employee_loan_balance_adjustment"}:
                req.employee_name = loan_name_map.get(req.entity_id)
    return render_template("admin/approvals/index.html", approvals=pending)


@admin_bp.post("/approvals/<int:request_id>/approve")
@login_required
def approvals_approve(request_id: int):
    if not _require_approver():
        return redirect(url_for("admin.approvals_dashboard"))

    review_note = (request.form.get("review_note") or "").strip()
    req = (
        db.session.query(ApprovalRequest)
        .filter(ApprovalRequest.request_id == request_id)
        .first()
    )
    if not req or req.status != "pending":
        flash("Request approval tidak valid.")
        return redirect(url_for("admin.approvals_dashboard"))

    try:
        if req.entity_type == "bill":
            _apply_bill_request(req, acted_by_user_id=getattr(current_user, "user_id", None))
        elif req.entity_type == "cashier_line":
            _apply_cashier_line_request(req)
        elif req.entity_type == "vendor_order_line":
            _apply_vendor_order_line_request(req)
        elif req.entity_type == "cashier_day":
            _apply_purchase_day_request(
                req,
                source="cashier",
                tx_type="cashier_expense",
                refund_type="transfer",
                label="kasir",
                acted_by_user_id=getattr(current_user, "user_id", None),
            )
        elif req.entity_type == "pasar_day":
            _apply_purchase_day_request(
                req,
                source="market",
                tx_type="pasar",
                refund_type="transfer",
                label="pasar",
                acted_by_user_id=getattr(current_user, "user_id", None),
            )
        elif req.entity_type == "employee_loan_monthly":
            _apply_employee_loan_monthly_request(req)
        elif req.entity_type == "employee_loan_balance_adjustment":
            _apply_employee_loan_balance_adjustment_request(req)
        elif req.entity_type == "employee_attendance_monthly_change":
            _apply_employee_attendance_monthly_change_request(req)
        else:
            flash("Tipe approval belum didukung.")
            return redirect(url_for("admin.approvals_dashboard"))

        req.status = "approved"
        req.reviewed_by_user_id = getattr(current_user, "user_id", None)
        req.reviewed_at = datetime.datetime.utcnow()
        req.review_note = review_note or None
        db.session.commit()
        flash("Approval disetujui.")
    except ValueError as exc:
        db.session.rollback()
        reason = str(exc)
        message = {
            "bill_missing": "Tagihan tidak ditemukan.",
            "bill_date_invalid": "Tanggal tagihan tidak valid.",
            "amount_invalid": "Jumlah tagihan tidak valid.",
            "cancel_with_payments": "Tagihan tidak bisa dibatalkan karena sudah ada pembayaran.",
            "cashier_line_missing": "Baris kasir tidak ditemukan.",
            "cashier_title_invalid": "Judul kasir tidak valid.",
            "cashier_amount_invalid": "Jumlah kasir tidak valid.",
            "vendor_order_line_missing": "Baris order vendor tidak ditemukan.",
            "vendor_line_item_invalid": "Nama item vendor tidak valid.",
            "vendor_line_qty_invalid": "Qty vendor tidak valid.",
            "vendor_line_price_invalid": "Harga vendor tidak valid.",
            "bill_cancelled": "Tagihan sudah dibatalkan.",
            "loan_missing": "Pinjaman tidak ditemukan.",
            "loan_monthly_invalid": "Potongan bulanan tidak valid.",
            "loan_balance_invalid": "Penyesuaian sisa hutang tidak valid.",
            "attendance_period_invalid": "Periode absensi tidak valid.",
            "attendance_days_invalid": "Jumlah hari absensi tidak valid.",
            "attendance_rows_invalid": "Data absensi yang diajukan tidak valid.",
            "purchase_day_missing": "Data pembelanjaan tidak ditemukan.",
            "purchase_day_date_invalid": "Tanggal pembelanjaan tidak valid.",
            "purchase_day_action_invalid": "Aksi pembelanjaan tidak valid.",
        }.get(reason, "Gagal memproses approval.")
        flash(message)
    except Exception:
        db.session.rollback()
        logger.exception(
            "approval_apply_failed",
            extra={
                "request_id": request_id,
                "entity_type": req.entity_type if req else None,
                "entity_id": req.entity_id if req else None,
            },
        )
        flash("Gagal memproses approval.")

    return redirect(url_for("admin.approvals_dashboard"))


@admin_bp.post("/approvals/<int:request_id>/reject")
@login_required
def approvals_reject(request_id: int):
    if not _require_approver():
        return redirect(url_for("admin.approvals_dashboard"))

    review_note = (request.form.get("review_note") or "").strip()
    req = (
        db.session.query(ApprovalRequest)
        .filter(ApprovalRequest.request_id == request_id)
        .first()
    )
    if not req or req.status != "pending":
        flash("Request approval tidak valid.")
        return redirect(url_for("admin.approvals_dashboard"))

    try:
        req.status = "rejected"
        req.reviewed_by_user_id = getattr(current_user, "user_id", None)
        req.reviewed_at = datetime.datetime.utcnow()
        req.review_note = review_note or None
        db.session.commit()
        flash("Approval ditolak.")
    except Exception:
        db.session.rollback()
        logger.exception(
            "approval_reject_failed",
            extra={
                "request_id": request_id,
                "entity_type": req.entity_type if req else None,
                "entity_id": req.entity_id if req else None,
            },
        )
        flash("Gagal memproses approval.")

    return redirect(url_for("admin.approvals_dashboard"))
