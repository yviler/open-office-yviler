import datetime
import logging
import os
from decimal import Decimal, InvalidOperation

from flask import render_template, request, redirect, url_for, flash, current_app
from flask_login import login_required, current_user
from sqlalchemy import func
from sqlalchemy.orm import selectinload
from werkzeug.utils import secure_filename

from app import db
from app.models.office.purchases import Category
from app.models.office.vendors import (
    Bill,
    BillPayment,
    BillAttachment,
    Vendor,
    VendorOrderLine,
)
from app.models.office.approvals import ApprovalRequest
from app.models.office.wallets import WalletTransaction
from utils.input_parsers import normalize_money
from utils.bill_refunds import create_bill_refunds
from utils.db.wallet import (
    get_wallet_list,
    hasSufficientBalance,
    isWalletValid,
    walletExist,
)
from . import office_bp

_ZERO = Decimal("0")
_PLANNED_WALLET_NOTE = "planned_wallet"
_REIMBURSE_NOTE = "needs_reimburse"
_VENDOR_CREDIT_NOTE = "vendor_credit"
_ALLOWED_BILL_EXTS = {"png", "jpg", "jpeg", "pdf"}
logger = logging.getLogger(__name__)


def _bills_blueprint() -> str:
    return request.blueprint if request.blueprint in {"office", "admin"} else "office"


def _bills_endpoint(name: str) -> str:
    return f"{_bills_blueprint()}.{name}"


def _render(template: str, **context):
    return render_template(template, bills_blueprint=_bills_blueprint(), **context)


def _active_wallets():
    return [wallet for wallet in get_wallet_list() if wallet["is_active"]]


def _wallet_map(wallets):
    return {wallet["wallet_id"]: wallet["name"] for wallet in wallets}


def _planned_wallet_id(bill: Bill):
    for payment in bill.payments:
        amount = payment.amount or _ZERO
        if amount <= _ZERO and (payment.note or "") == _PLANNED_WALLET_NOTE:
            return payment.wallet_id
    return None


def _needs_reimburse(bill: Bill) -> bool:
    for payment in bill.payments:
        note = (payment.note or "")
        reimbursed_at = getattr(payment, "reimbursed_at", None)
        if note.startswith(_REIMBURSE_NOTE) and not reimbursed_at:
            return True
    return False


def _display_note(note: str | None) -> str:
    if not note:
        return ""
    if note.startswith(_REIMBURSE_NOTE):
        return note[len(_REIMBURSE_NOTE):].lstrip(" :")
    if note == _VENDOR_CREDIT_NOTE:
        return "Kredit vendor"
    return note


def _paid_total(bill: Bill) -> Decimal:
    total = _ZERO
    for payment in bill.payments:
        amount = payment.amount or _ZERO
        if amount > _ZERO:
            total += amount
    return total


def _parse_decimal(value: str, field_name: str) -> Decimal | None:
    try:
        amount = Decimal(normalize_money(value) or "")
    except (InvalidOperation, TypeError):
        flash(f"{field_name} tidak valid.")
        return None
    if amount <= _ZERO:
        flash(f"{field_name} harus lebih dari 0.")
        return None
    return amount


def _save_bill_attachment(file_storage, bill_id: int) -> str | None:
    if not file_storage or not file_storage.filename:
        return None
    filename = secure_filename(file_storage.filename)
    if not filename or "." not in filename:
        return None
    ext = filename.rsplit(".", 1)[-1].lower()
    if ext not in _ALLOWED_BILL_EXTS:
        raise ValueError("attachment_invalid")
    base_dir = os.path.join(
        current_app.root_path,
        "..",
        "static",
        "uploads",
        "bills",
        str(bill_id),
    )
    os.makedirs(base_dir, exist_ok=True)
    file_path = os.path.join(base_dir, filename)
    file_storage.save(file_path)
    rel_path = os.path.relpath(
        file_path,
        os.path.join(current_app.root_path, "..", "static"),
    )
    return rel_path.replace(os.sep, "/")


@office_bp.route("/bills", methods=["GET"])
@login_required
def bills_index():
    wallets = _active_wallets()
    wallet_names = _wallet_map(wallets)

    today = datetime.date.today()
    default_start = today - datetime.timedelta(days=30)
    start_raw = request.args.get("start")
    end_raw = request.args.get("end")

    if start_raw:
        try:
            start_date = datetime.date.fromisoformat(start_raw)
        except ValueError:
            start_date = default_start
    else:
        start_date = default_start

    if end_raw:
        try:
            end_date = datetime.date.fromisoformat(end_raw)
        except ValueError:
            end_date = today
    else:
        end_date = today

    bill_query = (
        db.session.query(Bill)
        .options(selectinload(Bill.vendor), selectinload(Bill.payments))
        .filter(Bill.vendor_id.is_(None))
        .order_by(Bill.bill_date.desc(), Bill.bill_id.desc())
    )
    if start_date:
        bill_query = bill_query.filter(Bill.bill_date >= start_date)
    if end_date:
        bill_query = bill_query.filter(Bill.bill_date <= end_date)

    bills = bill_query.all()

    rows = []
    summary_unpaid = _ZERO
    summary_paid = _ZERO
    for bill in bills:
        paid_total = _paid_total(bill)
        remaining = (bill.amount or _ZERO) - paid_total
        if remaining < _ZERO:
            remaining = _ZERO
        if remaining > _ZERO and bill.status in {"unpaid", "partial"}:
            summary_unpaid += remaining
        summary_paid += paid_total

        planned_wallet_id = _planned_wallet_id(bill)
        planned_wallet_name = wallet_names.get(planned_wallet_id)
        needs_reimburse = _needs_reimburse(bill)

        rows.append(
            {
                "bill": bill,
                "paid_total": paid_total,
                "remaining": remaining,
                "planned_wallet_name": planned_wallet_name,
                "needs_reimburse": needs_reimburse,
            }
        )

    # Query ALL open bills regardless of date filter
    all_open_bills = (
        db.session.query(Bill)
        .options(selectinload(Bill.vendor), selectinload(Bill.payments))
        .filter(Bill.vendor_id.is_(None))
        .filter(Bill.status.in_(["unpaid", "partial"]))
        .order_by(Bill.bill_date.desc(), Bill.bill_id.desc())
        .all()
    )
    open_rows = []
    for bill in all_open_bills:
        paid_total = _paid_total(bill)
        remaining = (bill.amount or _ZERO) - paid_total
        if remaining < _ZERO:
            remaining = _ZERO
        planned_wallet_id = _planned_wallet_id(bill)
        planned_wallet_name = wallet_names.get(planned_wallet_id)
        needs_reimburse = _needs_reimburse(bill)
        open_rows.append(
            {
                "bill": bill,
                "paid_total": paid_total,
                "remaining": remaining,
                "planned_wallet_name": planned_wallet_name,
                "needs_reimburse": needs_reimburse,
            }
        )
    summary_unpaid = sum(
        (row["remaining"] for row in open_rows if row["remaining"] > _ZERO),
        _ZERO,
    )

    reimburse_query = (
        db.session.query(BillPayment, Bill, Vendor)
        .join(Bill, Bill.bill_id == BillPayment.bill_id)
        .outerjoin(Vendor, Vendor.vendor_id == Bill.vendor_id)
        .filter(BillPayment.note.like(f"{_REIMBURSE_NOTE}%"))
        .filter(BillPayment.amount > _ZERO)
        .filter(BillPayment.reimbursed_at.is_(None))
        .filter(Bill.status != "cancelled")
        .order_by(Bill.bill_date.desc(), Bill.bill_id.desc())
    )
    if _bills_blueprint() != "admin":
        reimburse_query = reimburse_query.filter(Bill.vendor_id.is_(None))
    reimburse_rows = reimburse_query.all()
    reimburse_total = _ZERO
    reimburse_wallet_totals: dict[int, Decimal] = {}
    reimburse_items = [
        {
            "payment_id": payment.payment_id,
            "bill_id": bill.bill_id,
            "bill_date": bill.bill_date,
            "description": bill.description,
            "amount": payment.amount,
            "vendor_name": vendor.name if vendor else "-",
            "wallet_name": wallet_names.get(payment.wallet_id, "-"),
        }
        for payment, bill, vendor in reimburse_rows
    ]
    for payment, _bill, _vendor in reimburse_rows:
        amount = payment.amount or _ZERO
        if amount <= _ZERO:
            continue
        reimburse_total += amount
        wallet_id = payment.wallet_id
        reimburse_wallet_totals[wallet_id] = (
            reimburse_wallet_totals.get(wallet_id, _ZERO) + amount
        )
    reimburse_breakdown = [
        {
            "wallet_id": wallet_id,
            "wallet_name": wallet_names.get(wallet_id, "-"),
            "amount": amount,
        }
        for wallet_id, amount in sorted(
            reimburse_wallet_totals.items(),
            key=lambda item: (wallet_names.get(item[0], "") or "", item[0]),
        )
    ]

    return _render(
        "office/bills/index.html",
        bills=rows,
        open_bills=open_rows,
        summary_unpaid=summary_unpaid,
        summary_paid=summary_paid,
        open_count=len(open_rows),
        reimburse_items=reimburse_items,
        reimburse_total=reimburse_total,
        reimburse_breakdown=reimburse_breakdown,
        wallets=wallets,
        start_date=start_date,
        end_date=end_date,
    )


@office_bp.get("/bills/all")
@login_required
def bills_all():
    today = datetime.date.today()
    default_start = today - datetime.timedelta(days=30)

    start_raw = request.args.get("start")
    end_raw = request.args.get("end")
    status_raw = request.args.get("status") or ""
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
            selectinload(Bill.category),
            selectinload(Bill.payments),
        )
        .filter(Bill.vendor_id.is_(None))
        .order_by(Bill.bill_date.desc(), Bill.bill_id.desc())
    )
    if start_date:
        query = query.filter(Bill.bill_date >= start_date)
    if end_date:
        query = query.filter(Bill.bill_date <= end_date)
    if status_raw in {"unpaid", "partial", "paid", "cancelled"}:
        query = query.filter(Bill.status == status_raw)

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
        paid_total = _paid_total(bill)
        remaining = (bill.amount or _ZERO) - paid_total
        if remaining < _ZERO:
            remaining = _ZERO
        total_amount += bill.amount or _ZERO
        total_paid += paid_total
        total_remaining += remaining
        rows.append(
            {
                "bill": bill,
                "paid_total": paid_total,
                "remaining": remaining,
            }
        )

    categories = (
        db.session.query(Category)
        .filter(Category.scope == "bill")
        .order_by(Category.name.asc())
        .all()
    )

    return _render(
        "office/bills/all.html",
        rows=rows,
        categories=categories,
        start_date=start_date,
        end_date=end_date,
        status=status_raw,
        category_id=category_raw,
        total_amount=total_amount,
        total_paid=total_paid,
        total_remaining=total_remaining,
    )


@office_bp.route("/bills/new", methods=["GET", "POST"])
@login_required
def bills_new():
    wallets = _active_wallets()
    categories = (
        db.session.query(Category)
        .filter(Category.scope == "bill", Category.is_active.is_(True))
        .order_by(Category.name.asc())
        .all()
    )

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        details = (request.form.get("details") or "").strip()
        description = title if not details else f"{title} — {details}"

        bill_date_raw = request.form.get("bill_date")
        amount_raw = request.form.get("amount")
        payment_state = request.form.get("payment_state") or "unpaid"
        if payment_state not in {"unpaid", "paid"}:
            payment_state = "unpaid"
        category_id_raw = request.form.get("category_id")

        planned_wallet_raw = request.form.get("planned_wallet_id")
        paid_wallet_raw = request.form.get("paid_wallet_id")
        paid_amount_raw = request.form.get("payment_amount")
        payment_date_raw = request.form.get("payment_date") or bill_date_raw
        needs_reimburse = request.form.get("needs_reimburse") == "on"
        reimburse_wallet_raw = request.form.get("reimburse_wallet_id")
        attachment = request.files.get("bill_attachment")

        if not title:
            flash("Nama tagihan wajib diisi.")
            return _render(
                "office/bills/new.html",
                wallets=wallets,
                categories=categories,
            )

        try:
            bill_date = datetime.date.fromisoformat(bill_date_raw)
        except (TypeError, ValueError):
            flash("Tanggal tagihan tidak valid.")
            return _render(
                "office/bills/new.html",
                wallets=wallets,
                categories=categories,
            )

        amount = _parse_decimal(amount_raw, "Jumlah tagihan")
        if amount is None:
            return _render(
                "office/bills/new.html",
                wallets=wallets,
                categories=categories,
            )

        category_id = None
        if category_id_raw:
            try:
                category_id = int(category_id_raw)
            except (TypeError, ValueError):
                category_id = None

        planned_wallet_id = None
        if planned_wallet_raw:
            try:
                planned_wallet_id = int(planned_wallet_raw)
            except (TypeError, ValueError):
                planned_wallet_id = None

        is_paid = payment_state == "paid"
        paid_wallet_id = None
        payment_date = None
        paid_amount = None
        reimburse_wallet_id = None
        reimburse_label = ""
        if is_paid:
            paid_amount = _parse_decimal(paid_amount_raw, "Jumlah pembayaran")
            if paid_amount is None:
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )

            try:
                payment_date = datetime.date.fromisoformat(payment_date_raw)
            except (TypeError, ValueError):
                flash("Tanggal bayar tidak valid.")
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )

            if paid_wallet_raw:
                try:
                    paid_wallet_id = int(paid_wallet_raw)
                except (TypeError, ValueError):
                    paid_wallet_id = None

            if not paid_wallet_id or not isWalletValid(paid_wallet_id):
                flash("Dompet pembayaran belum dipilih atau tidak aktif.")
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )

            if not hasSufficientBalance(paid_wallet_id, paid_amount):
                flash("Saldo dompet tidak mencukupi.")
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )
            if needs_reimburse and not reimburse_wallet_raw:
                flash("Dompet sumber reimburse wajib dipilih.")
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )
            if needs_reimburse and reimburse_wallet_raw:
                try:
                    reimburse_wallet_id = int(reimburse_wallet_raw)
                except (TypeError, ValueError):
                    reimburse_wallet_id = None
                if not reimburse_wallet_id or not isWalletValid(reimburse_wallet_id):
                    flash("Dompet sumber reimburse belum dipilih atau tidak aktif.")
                    return _render(
                        "office/bills/new.html",
                        wallets=wallets,
                        categories=categories,
                    )
                wallet_names = _wallet_map(wallets)
                reimburse_label = wallet_names.get(reimburse_wallet_id, "")
        else:
            if not planned_wallet_id or not isWalletValid(planned_wallet_id):
                flash("Dompet rencana bayar belum dipilih atau tidak aktif.")
                return _render(
                    "office/bills/new.html",
                    wallets=wallets,
                    categories=categories,
                )

        try:
            with db.session.begin_nested():
                bill = Bill(
                    vendor_id=None,
                    category_id=category_id,
                    bill_date=bill_date,
                    amount=amount,
                    description=description,
                    status="paid" if is_paid and paid_amount >= amount else "partial" if is_paid else "unpaid",
                    created_by_user_id=getattr(current_user, "user_id", None),
                )
                db.session.add(bill)
                db.session.flush()

                if not is_paid and planned_wallet_id:
                    planned_payment = BillPayment(
                        bill_id=bill.bill_id,
                        wallet_id=planned_wallet_id,
                        payment_date=bill_date,
                        amount=_ZERO,
                        note=_PLANNED_WALLET_NOTE,
                    )
                    db.session.add(planned_payment)

                if is_paid:
                    tx = WalletTransaction(
                        tx_date=payment_date,
                        from_wallet_id=paid_wallet_id,
                        to_wallet_id=None,
                        amount=paid_amount,
                        type="bill_payment",
                        description=description,
                        source_table="bills",
                        source_id=bill.bill_id,
                        created_by_user_id=getattr(current_user, "user_id", None),
                    )
                    db.session.add(tx)
                    db.session.flush()

                    payment = BillPayment(
                        bill_id=bill.bill_id,
                        wallet_id=paid_wallet_id,
                        payment_date=payment_date,
                        amount=paid_amount,
                        tx_id=tx.tx_id,
                        note=(
                            f"{_REIMBURSE_NOTE}: dari {reimburse_label}"
                            if needs_reimburse and reimburse_label
                            else _REIMBURSE_NOTE
                            if needs_reimburse
                            else "paid_correct"
                        ),
                    )
                    db.session.add(payment)

                attachment_path = _save_bill_attachment(attachment, bill.bill_id)
                if attachment_path:
                    attachment_row = BillAttachment(
                        bill_id=bill.bill_id,
                        kind="bill",
                        file_path=attachment_path,
                        uploaded_by_user_id=getattr(current_user, "user_id", None),
                    )
                    db.session.add(attachment_row)
            db.session.commit()

        except ValueError as exc:
            db.session.rollback()
            if str(exc) == "attachment_invalid":
                flash("File tagihan harus berupa PNG, JPG, atau PDF.")
            else:
                flash("Gagal menyimpan tagihan.")
            return _render(
                "office/bills/new.html",
                wallets=wallets,
                categories=categories,
            )
        except Exception:
            db.session.rollback()
            flash("Gagal menyimpan tagihan.")
            return _render(
                "office/bills/new.html",
                wallets=wallets,
                categories=categories,
            )

        flash("Tagihan berhasil disimpan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    return _render(
        "office/bills/new.html",
        wallets=wallets,
        categories=categories,
    )


@office_bp.route("/bills/<int:bill_id>", methods=["GET"])
@login_required
def bills_detail(bill_id: int):
    wallets = _active_wallets()
    wallet_names = _wallet_map(wallets)
    today = datetime.date.today()

    bill = (
        db.session.query(Bill)
        .options(
            selectinload(Bill.vendor),
            selectinload(Bill.payments),
            selectinload(Bill.attachments),
        )
        .filter(Bill.bill_id == bill_id)
        .first()
    )
    if not bill:
        flash("Tagihan tidak ditemukan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    paid_total = _paid_total(bill)
    remaining = (bill.amount or _ZERO) - paid_total
    if remaining < _ZERO:
        remaining = _ZERO
    planned_wallet_id = _planned_wallet_id(bill)
    needs_reimburse = _needs_reimburse(bill)

    payments = []
    for payment in bill.payments:
        amount = payment.amount or _ZERO
        if amount > _ZERO:
            note = payment.note or ""
            reimbursed_at = getattr(payment, "reimbursed_at", None)
            payments.append(
                {
                    "payment": payment,
                    "display_note": _display_note(note),
                    "needs_reimburse": note.startswith(_REIMBURSE_NOTE) and not reimbursed_at,
                    "reimbursed_at": reimbursed_at,
                }
            )

    approval_logs = (
        db.session.query(ApprovalRequest)
        .options(
            selectinload(ApprovalRequest.requested_by),
            selectinload(ApprovalRequest.reviewed_by),
        )
        .filter(
            ApprovalRequest.entity_type == "bill",
            ApprovalRequest.entity_id == bill.bill_id,
        )
        .order_by(ApprovalRequest.requested_at.desc())
        .all()
    )

    cancel_log = next(
        (
            log
            for log in approval_logs
            if log.action == "cancel" and log.status == "approved"
        ),
        None,
    )

    vendor_order_lines = []
    if bill.vendor_id:
        vendor_order_lines = (
            db.session.query(VendorOrderLine)
            .filter(VendorOrderLine.bill_id == bill.bill_id)
            .order_by(VendorOrderLine.line_id.asc())
            .all()
        )

    return _render(
        "office/bills/detail.html",
        bill=bill,
        payments=payments,
        paid_total=paid_total,
        remaining=remaining,
        wallets=wallets,
        wallet_names=wallet_names,
        planned_wallet_id=planned_wallet_id,
        needs_reimburse=needs_reimburse,
        today=today,
        approval_logs=approval_logs,
        cancel_log=cancel_log,
        vendor_order_lines=vendor_order_lines,
    )


@office_bp.post("/bills/<int:bill_id>/pay")
@login_required
def bills_pay(bill_id: int):
    bill = (
        db.session.query(Bill)
        .options(selectinload(Bill.payments))
        .filter(Bill.bill_id == bill_id)
        .first()
    )
    if not bill:
        flash("Tagihan tidak ditemukan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    if bill.status == "cancelled":
        flash("Tagihan sudah dibatalkan.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    amount_raw = request.form.get("amount")
    payment_date_raw = request.form.get("payment_date")
    wallet_raw = request.form.get("wallet_id")
    note = (request.form.get("note") or "").strip()
    payment_type = request.form.get("payment_type") or "paid_correct"
    if payment_type not in {"paid_correct", "paid_reimburse"}:
        payment_type = "paid_correct"

    amount = _parse_decimal(amount_raw, "Jumlah pembayaran")
    if amount is None:
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    try:
        payment_date = datetime.date.fromisoformat(payment_date_raw)
    except (TypeError, ValueError):
        flash("Tanggal pembayaran tidak valid.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    try:
        wallet_id = int(wallet_raw)
    except (TypeError, ValueError):
        wallet_id = None

    if not wallet_id or not isWalletValid(wallet_id):
        flash("Dompet pembayaran belum dipilih atau tidak aktif.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    if not hasSufficientBalance(wallet_id, amount):
        flash("Saldo dompet tidak mencukupi.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    needs_reimburse = payment_type == "paid_reimburse"
    if needs_reimburse:
        note = f"{_REIMBURSE_NOTE}: {note}" if note else _REIMBURSE_NOTE

    paid_total = _paid_total(bill)
    remaining = (bill.amount or _ZERO) - paid_total
    if remaining <= _ZERO:
        flash("Tagihan sudah lunas.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    try:
        with db.session.begin_nested():
            tx = WalletTransaction(
                tx_date=payment_date,
                from_wallet_id=wallet_id,
                to_wallet_id=None,
                amount=amount,
                type="bill_payment",
                description=bill.description,
                source_table="bills",
                source_id=bill.bill_id,
                created_by_user_id=getattr(current_user, "user_id", None),
            )
            db.session.add(tx)
            db.session.flush()

            payment = BillPayment(
                bill_id=bill.bill_id,
                wallet_id=wallet_id,
                payment_date=payment_date,
                amount=amount,
                tx_id=tx.tx_id,
                note=note or None,
            )
            db.session.add(payment)

            paid_total = db.session.query(
                func.coalesce(func.sum(BillPayment.amount), 0)
            ).filter(
                BillPayment.bill_id == bill.bill_id,
                BillPayment.amount > _ZERO,
            ).scalar()
            if paid_total >= bill.amount:
                bill.status = "paid"
            else:
                bill.status = "partial"
        db.session.commit()

    except Exception:
        db.session.rollback()
        flash("Gagal menyimpan pembayaran.")
        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))

    flash("Pembayaran berhasil disimpan.")
    return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill_id))


@office_bp.route("/bills/<int:bill_id>/edit", methods=["GET", "POST"])
@login_required
def bills_edit(bill_id: int):
    bill = (
        db.session.query(Bill)
        .options(selectinload(Bill.payments), selectinload(Bill.vendor))
        .filter(Bill.bill_id == bill_id)
        .first()
    )
    if not bill:
        flash("Tagihan tidak ditemukan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    categories = (
        db.session.query(Category)
        .filter(Category.scope == "bill")
        .order_by(Category.name.asc())
        .all()
    )
    paid_total = _paid_total(bill)
    remaining = (bill.amount or _ZERO) - paid_total
    if remaining < _ZERO:
        remaining = _ZERO

    if request.method == "POST":
        description = (request.form.get("description") or "").strip()
        bill_date_raw = request.form.get("bill_date")
        amount_raw = request.form.get("amount")
        category_id_raw = request.form.get("category_id")
        cancel_bill = request.form.get("cancel_bill") == "on"
        request_note = (request.form.get("request_note") or "").strip()

        try:
            bill_date = datetime.date.fromisoformat(bill_date_raw)
        except (TypeError, ValueError):
            flash("Tanggal tagihan tidak valid.")
            return _render(
                "office/bills/edit.html",
                bill=bill,
                categories=categories,
                paid_total=paid_total,
                remaining=remaining,
            )

        amount = _parse_decimal(amount_raw, "Jumlah tagihan")
        if amount is None:
            return _render(
                "office/bills/edit.html",
                bill=bill,
                categories=categories,
                paid_total=paid_total,
                remaining=remaining,
            )

        category_id = None
        if category_id_raw:
            try:
                category_id = int(category_id_raw)
            except (TypeError, ValueError):
                category_id = None

        should_set_partial = (
            not cancel_bill
            and bill.status == "paid"
            and paid_total < amount
        )
        desired_status = (
            "cancelled"
            if cancel_bill
            else "partial"
            if should_set_partial
            else bill.status
        )

        old_data = {
            "description": bill.description,
            "bill_date": bill.bill_date.isoformat() if bill.bill_date else None,
            "amount": str(bill.amount) if bill.amount is not None else None,
            "category_id": bill.category_id,
            "status": bill.status,
        }
        new_data = {
            "description": description or None,
            "bill_date": bill_date.isoformat(),
            "amount": str(amount),
            "category_id": category_id,
            "status": desired_status,
            "request_note": request_note or None,
        }

        pending_exists = (
            db.session.query(ApprovalRequest)
            .filter(
                ApprovalRequest.entity_type == "bill",
                ApprovalRequest.entity_id == bill.bill_id,
                ApprovalRequest.status == "pending",
            )
            .first()
        )
        if pending_exists and getattr(current_user, "role", None) == "staff":
            flash("Masih ada permintaan perubahan yang menunggu approval.")
            return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill.bill_id))

        is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
        try:
            if is_privileged:
                if cancel_bill and bill.status != "cancelled":
                    create_bill_refunds(
                        bill,
                        refund_date=datetime.date.today(),
                        created_by_user_id=getattr(current_user, "user_id", None),
                        description=f"Refund pembatalan bill {bill.bill_id}",
                    )
                bill.description = new_data["description"]
                bill.bill_date = bill_date
                bill.amount = amount
                bill.category_id = category_id
                bill.status = desired_status
                db.session.add(
                    ApprovalRequest(
                        entity_type="bill",
                        entity_id=bill.bill_id,
                        action="cancel" if cancel_bill else "update",
                        old_data=old_data,
                        new_data=new_data,
                        status="approved",
                        requested_by_user_id=getattr(current_user, "user_id", None),
                        reviewed_by_user_id=getattr(current_user, "user_id", None),
                        reviewed_at=datetime.datetime.utcnow(),
                        review_note=request_note or None,
                    )
                )
                db.session.commit()
                flash("Tagihan berhasil diperbarui.")
            else:
                db.session.add(
                    ApprovalRequest(
                        entity_type="bill",
                        entity_id=bill.bill_id,
                        action="cancel" if cancel_bill else "update",
                        old_data=old_data,
                        new_data=new_data,
                        status="pending",
                        requested_by_user_id=getattr(current_user, "user_id", None),
                    )
                )
                db.session.commit()
                flash("Perubahan dikirim untuk approval admin.")
        except Exception:
            db.session.rollback()
            logger.exception(
                "bill_update_failed",
                extra={
                    "bill_id": bill.bill_id,
                    "cancel_bill": cancel_bill,
                    "user_id": getattr(current_user, "user_id", None),
                },
            )
            flash("Gagal menyimpan perubahan tagihan.")

        return redirect(url_for(_bills_endpoint("bills_detail"), bill_id=bill.bill_id))

    return _render(
        "office/bills/edit.html",
        bill=bill,
        categories=categories,
        paid_total=paid_total,
        remaining=remaining,
    )


@office_bp.route("/bills/categories", methods=["GET", "POST"])
@login_required
def bills_categories():
    categories = (
        db.session.query(Category)
        .filter(Category.scope == "bill")
        .order_by(Category.is_active.desc(), Category.name.asc())
        .all()
    )

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        note = (request.form.get("note") or "").strip()
        is_active = request.form.get("is_active") == "on"

        if not name:
            flash("Nama kategori wajib diisi.")
            return _render(
                "office/bills/categories.html",
                categories=categories,
            )

        existing = (
            db.session.query(Category)
            .filter(Category.scope == "bill")
            .filter(func.lower(Category.name) == name.lower())
            .first()
        )
        if existing:
            flash("Nama kategori sudah ada.")
            return _render(
                "office/bills/categories.html",
                categories=categories,
            )

        try:
            category = Category(
                name=name,
                scope="bill",
                is_active=is_active,
                note=note or None,
            )
            db.session.add(category)
            db.session.commit()
            flash("Kategori berhasil dibuat.")
        except Exception:
            db.session.rollback()
            flash("Gagal membuat kategori.")
        return redirect(url_for(_bills_endpoint("bills_categories")))

    return _render(
        "office/bills/categories.html",
        categories=categories,
    )


@office_bp.post("/bills/reimburse")
@login_required
def bills_reimburse():
    if getattr(current_user, "role", None) not in {"admin", "manager", "staff"}:
        flash("Akses reimburse dibatasi untuk staff.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    payment_id_raw = request.form.get("payment_id")
    from_wallet_raw = request.form.get("from_wallet_id")

    try:
        payment_id = int(payment_id_raw)
        from_wallet_id = int(from_wallet_raw)
    except (TypeError, ValueError):
        flash("Input reimburse tidak valid.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    if not isWalletValid(from_wallet_id):
        flash("Dompet sumber reimburse belum dipilih atau tidak aktif.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    row = (
        db.session.query(BillPayment, Bill)
        .join(Bill, Bill.bill_id == BillPayment.bill_id)
        .filter(BillPayment.payment_id == payment_id)
        .first()
    )
    if not row:
        flash("Data pembayaran tidak ditemukan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    payment, bill = row
    if not (payment.note or "").startswith(_REIMBURSE_NOTE):
        flash("Pembayaran ini tidak perlu reimburse.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    if payment.reimbursed_at is not None:
        flash("Pembayaran ini sudah direimburse.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    to_wallet_id = payment.wallet_id
    if not walletExist(to_wallet_id):
        flash("Dompet tujuan reimburse tidak valid.")
        return redirect(url_for(_bills_endpoint("bills_index")))
    if from_wallet_id == to_wallet_id:
        flash("Dompet sumber dan tujuan reimburse tidak boleh sama.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    amount = payment.amount
    if amount is None or amount <= 0:
        flash("Jumlah reimburse tidak valid.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    if not hasSufficientBalance(from_wallet_id, amount):
        flash("Saldo dompet sumber tidak mencukupi.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    description = bill.description or f"Reimburse bill {bill.bill_id}"
    try:
        with db.session.begin_nested():
            tx = WalletTransaction(
                tx_date=datetime.date.today(),
                from_wallet_id=from_wallet_id,
                to_wallet_id=to_wallet_id,
                amount=amount,
                type="transfer",
                description=description,
                source_table="bill_payments",
                source_id=payment.payment_id,
                created_by_user_id=getattr(current_user, "user_id", None),
            )
            db.session.add(tx)
            payment.reimbursed_at = datetime.datetime.utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Reimburse gagal disimpan.")
        return redirect(url_for(_bills_endpoint("bills_index")))

    flash("Reimburse berhasil disimpan.")
    return redirect(url_for(_bills_endpoint("bills_index")))


@office_bp.route("/bills/categories/<int:category_id>/edit", methods=["GET", "POST"])
@login_required
def bills_categories_edit(category_id: int):
    category = (
        db.session.query(Category)
        .filter(Category.category_id == category_id, Category.scope == "bill")
        .first()
    )
    if not category:
        flash("Kategori tidak ditemukan.")
        return redirect(url_for(_bills_endpoint("bills_categories")))

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        note = (request.form.get("note") or "").strip()
        is_active = request.form.get("is_active") == "on"

        if not name:
            flash("Nama kategori wajib diisi.")
            return _render(
                "office/bills/category_edit.html",
                category=category,
            )

        existing = (
            db.session.query(Category)
            .filter(Category.scope == "bill")
            .filter(func.lower(Category.name) == name.lower())
            .filter(Category.category_id != category.category_id)
            .first()
        )
        if existing:
            flash("Nama kategori sudah ada.")
            return _render(
                "office/bills/category_edit.html",
                category=category,
            )

        try:
            category.name = name
            category.note = note or None
            category.is_active = is_active
            db.session.commit()
            flash("Kategori berhasil diperbarui.")
        except Exception:
            db.session.rollback()
            flash("Gagal memperbarui kategori.")
        return redirect(url_for(_bills_endpoint("bills_categories")))

    return _render(
        "office/bills/category_edit.html",
        category=category,
    )
