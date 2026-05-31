import datetime
import logging
from decimal import Decimal, InvalidOperation

from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from sqlalchemy import func, or_

from app import db
from app.models.office.approvals import ApprovalRequest
from app.models.office.purchases import Purchase, PurchaseLine
from app.models.office.wallets import WalletTransaction
from utils.db.cashier import (
    record_cashier_expenses,
    get_cashier_daily_totals,
    get_cashier_day_summary,
    get_cashier_lines,
    get_cashier_line,
    cashier_carryover_exists,
    get_sales_cash_total,
    is_carryover_row,
    CARRYOVER_TITLE,
    CARRYOVER_NOTE_PREFIX,
)
from utils.input_parsers import normalize_money
from utils.purchase_days import (
    day_key as purchase_day_key,
    get_purchase_day_summary,
    move_purchase_day,
    cancel_purchase_day,
)
from . import office_bp

logger = logging.getLogger(__name__)

def _parse_date(raw_value, fallback_date):
    if not raw_value:
        return fallback_date, None
    try:
        return datetime.date.fromisoformat(raw_value), None
    except ValueError:
        return fallback_date, "Format tanggal tidak valid."


def _parse_iso_date(raw_value: str | None) -> datetime.date | None:
    if not raw_value:
        return None
    try:
        return datetime.date.fromisoformat(raw_value)
    except ValueError:
        return None

def _carryover_amount(balance_before: Decimal) -> Decimal:
    if balance_before < 0:
        return -balance_before
    return Decimal("0")

def _render_cashier_input(
    *,
    today,
    purchase_date,
    rows,
    cash_balance,
    existing_total,
    existing_count,
    carryover_amount,
    cashier_blueprint,
):
    return render_template(
        "office/cashier/input.html",
        today=today,
        purchase_date=purchase_date,
        purchase_date_iso=purchase_date.isoformat(),
        rows=rows,
        cash_balance=cash_balance,
        existing_total=existing_total,
        existing_count=existing_count,
        carryover_amount=carryover_amount,
        cashier_blueprint=cashier_blueprint,
    )

def _update_cashier_wallet_tx(purchase_id: int) -> None:
    total_amount = (
        db.session.query(
            func.coalesce(func.sum(PurchaseLine.qty * PurchaseLine.price), 0)
        )
        .filter(PurchaseLine.purchase_id == purchase_id)
        .filter(
            or_(
                PurchaseLine.note.is_(None),
                ~PurchaseLine.note.like(f"%s%%" % CARRYOVER_NOTE_PREFIX),
            )
        )
        .scalar()
        or Decimal("0")
    )
    tx = (
        db.session.query(WalletTransaction)
        .filter(
            WalletTransaction.source_table == "purchases",
            WalletTransaction.source_id == purchase_id,
            WalletTransaction.type == "cashier_expense",
        )
        .first()
    )
    if tx:
        tx.amount = total_amount


@office_bp.route("/cashier", methods=["GET"])
@login_required
def cashier_dashboard():
    cashier_blueprint = request.blueprint or "office"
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

    cash_balance = get_sales_cash_total(today)

    daily_rows = get_cashier_daily_totals(
        start_date=start_date, end_date=end_date
    )

    return render_template(
        "office/cashier/dashboard.html",
        today=today.isoformat(),
        cash_balance=cash_balance,
        recent=daily_rows,
        start_date=start_date,
        end_date=end_date,
        cashier_blueprint=cashier_blueprint,
    )


@office_bp.route("/cashier/input", methods=["GET", "POST"])
@login_required
def cashier_input():
    cashier_blueprint = request.blueprint or "office"
    today = datetime.date.today()
    purchase_date_raw = request.values.get("purchase_date")
    purchase_date, date_error = _parse_date(purchase_date_raw, today)
    if date_error and request.method == "GET":
        flash(date_error)

    existing_summary = get_cashier_day_summary(purchase_date) or {}
    existing_total = existing_summary.get("total") or Decimal("0")
    existing_count = existing_summary.get("line_count") or 0

    cash_available = get_sales_cash_total(purchase_date)
    prev_date = purchase_date - datetime.timedelta(days=1)
    prev_sales = get_sales_cash_total(prev_date)
    prev_summary = get_cashier_day_summary(prev_date) or {}
    prev_total = prev_summary.get("total") or Decimal("0")
    carryover_amount = _carryover_amount(prev_sales - prev_total)

    rows = []
    current_rows = []

    if request.method == "GET":
        if (
            carryover_amount > 0
            and not cashier_carryover_exists(purchase_date)
            and existing_count == 0
        ):
            prev_date = purchase_date - datetime.timedelta(days=1)
            carryover_note = f"{CARRYOVER_NOTE_PREFIX}{prev_date.isoformat()}"
            rows.append(
                {
                    "title": CARRYOVER_TITLE,
                    "description": f"Kekurangan cash kemarin ({prev_date.isoformat()})",
                    "amount": str(carryover_amount),
                    "locked": True,
                    "carryover_note": carryover_note,
                }
            )

    if request.method == "POST":
        if date_error:
            flash(date_error)
            return _render_cashier_input(
                today=today,
                purchase_date=today,
                rows=current_rows,
                cash_balance=cash_available,
                existing_total=existing_total,
                existing_count=existing_count,
                carryover_amount=carryover_amount,
                cashier_blueprint=cashier_blueprint,
            )

        titles = request.form.getlist("title")
        descriptions = request.form.getlist("description")
        amounts = request.form.getlist("amount")
        carryover_flags = request.form.getlist("is_carryover")
        carryover_notes = request.form.getlist("carryover_note")

        for title, description, amount_raw, flag, carryover_note in zip(
            titles, descriptions, amounts, carryover_flags, carryover_notes
        ):
            title = (title or "").strip()
            description = (description or "").strip()
            amount_raw = (amount_raw or "").strip()
            flag = (flag or "0").strip()
            carryover_note = (carryover_note or "").strip()
            is_carryover_flag = flag == "1"

            if not title and not description and not amount_raw:
                continue

            if not title or not amount_raw:
                flash("Judul dan jumlah wajib diisi.")
                current_rows.append(
                    {
                        "title": title,
                        "description": description,
                        "amount": amount_raw,
                        "locked": is_carryover_flag,
                        "carryover_note": carryover_note if is_carryover_flag else "",
                    }
                )
                return _render_cashier_input(
                    today=today,
                    purchase_date=purchase_date,
                    rows=current_rows,
                    cash_balance=cash_available,
                    existing_total=existing_total,
                    existing_count=existing_count,
                    carryover_amount=carryover_amount,
                    cashier_blueprint=cashier_blueprint,
                )

            try:
                amount = Decimal(normalize_money(amount_raw) or "")
            except (InvalidOperation, TypeError):
                flash("Jumlah harus berupa angka.")
                current_rows.append(
                    {
                        "title": title,
                        "description": description,
                        "amount": amount_raw,
                        "locked": is_carryover_flag,
                        "carryover_note": carryover_note if is_carryover_flag else "",
                    }
                )
                return _render_cashier_input(
                    today=today,
                    purchase_date=purchase_date,
                    rows=current_rows,
                    cash_balance=cash_available,
                    existing_total=existing_total,
                    existing_count=existing_count,
                    carryover_amount=carryover_amount,
                    cashier_blueprint=cashier_blueprint,
                )

            if amount <= 0:
                flash("Jumlah harus lebih dari 0.")
                current_rows.append(
                    {
                        "title": title,
                        "description": description,
                        "amount": amount_raw,
                        "locked": is_carryover_flag,
                        "carryover_note": carryover_note if is_carryover_flag else "",
                    }
                )
                return _render_cashier_input(
                    today=today,
                    purchase_date=purchase_date,
                    rows=current_rows,
                    cash_balance=cash_available,
                    existing_total=existing_total,
                    existing_count=existing_count,
                    carryover_amount=carryover_amount,
                    cashier_blueprint=cashier_blueprint,
                )

            note_value = carryover_note if is_carryover_flag else description
            if not is_carryover_flag:
                is_carryover_flag = is_carryover_row(title, note_value)
            row_payload = {
                "title": title,
                "description": note_value or None,
                "amount": amount,
                "is_carryover": is_carryover_flag,
            }
            rows.append(row_payload)
            current_rows.append(
                {
                    "title": title,
                    "description": description,
                    "amount": amount_raw,
                    "locked": row_payload["is_carryover"],
                    "carryover_note": carryover_note if row_payload["is_carryover"] else "",
                }
            )

        if not rows:
            flash("Data kosong, isi sebelum submit.")
            return redirect(
                url_for(
                    f"{cashier_blueprint}.cashier_input",
                    purchase_date=purchase_date.isoformat(),
                )
            )

        try:
            record_cashier_expenses(
                purchase_date=purchase_date,
                rows=rows,
                note=None,
                wallet_id=None,
            )
        except Exception:
            flash("Gagal menyimpan pengeluaran kasir.")
            return _render_cashier_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                cash_balance=cash_available,
                existing_total=existing_total,
                existing_count=existing_count,
                carryover_amount=carryover_amount,
                cashier_blueprint=cashier_blueprint,
            )

        flash("Pengeluaran kasir tersimpan.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=purchase_date.isoformat())
        )

    return _render_cashier_input(
        today=today,
        purchase_date=purchase_date,
        rows=rows,
        cash_balance=cash_available,
        existing_total=existing_total,
        existing_count=existing_count,
        carryover_amount=carryover_amount,
        cashier_blueprint=cashier_blueprint,
    )


@office_bp.get("/cashier/day", defaults={"date": None})
@office_bp.get("/cashier/day/<date>")
@login_required
def cashier_day(date=None):
    cashier_blueprint = request.blueprint or "office"
    date_value = date
    if not date_value:
        date_value = request.args.get("date")
        if not date_value:
            flash("Tanggal belum dipilih.")
            return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))
        return redirect(url_for(f"{cashier_blueprint}.cashier_day", date=date_value))

    try:
        parsed_date = datetime.date.fromisoformat(date_value)
    except ValueError:
        flash("Format tanggal tidak valid.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    rows = get_cashier_lines(parsed_date)
    line_ids = [row["line_id"] for row in rows]
    pending_map = {}
    if line_ids:
        pending = (
            db.session.query(ApprovalRequest)
            .filter(
                ApprovalRequest.entity_type == "cashier_line",
                ApprovalRequest.status == "pending",
                ApprovalRequest.entity_id.in_(line_ids),
            )
            .all()
        )
        pending_map = {req.entity_id: req for req in pending}

    day_pending = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "cashier_day",
            ApprovalRequest.entity_id == purchase_day_key(parsed_date),
            ApprovalRequest.status == "pending",
        )
        .first()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}

    return render_template(
        "office/cashier/day.html",
        rows=rows,
        pending_map=pending_map,
        day_pending=day_pending,
        view_date=parsed_date,
        carryover_prefix=CARRYOVER_NOTE_PREFIX,
        cashier_blueprint=cashier_blueprint,
        is_privileged=is_privileged,
    )


@office_bp.post("/cashier/day/<date>/update")
@login_required
def cashier_day_update(date):
    cashier_blueprint = request.blueprint or "office"
    parsed_date = _parse_iso_date(date)
    if not parsed_date:
        flash("Format tanggal tidak valid.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    new_date_raw = request.form.get("new_date")
    request_note = (request.form.get("request_note") or "").strip()
    new_date = _parse_iso_date(new_date_raw)
    if not new_date:
        flash("Tanggal baru tidak valid.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
        )

    if new_date == parsed_date:
        flash("Tanggal baru sama dengan tanggal sebelumnya.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
        )

    day_id = purchase_day_key(parsed_date)
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "cashier_day",
            ApprovalRequest.entity_id == day_id,
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
    if pending_requests and not is_privileged:
        flash("Masih ada permintaan perubahan yang menunggu approval.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
        )

    summary = get_purchase_day_summary("cashier", parsed_date)
    if summary["purchase_count"] == 0:
        flash("Data kasir tidak ditemukan.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    old_data = {
        "date": parsed_date.isoformat(),
        "total": str(summary["total"]),
        "line_count": summary["line_count"],
        "purchase_count": summary["purchase_count"],
    }
    new_data = {
        "date": new_date.isoformat(),
        "request_note": request_note or None,
    }

    try:
        if is_privileged:
            move_purchase_day(
                source="cashier",
                old_date=parsed_date,
                new_date=new_date,
                tx_type="cashier_expense",
            )
            for pending in pending_requests:
                pending.status = "rejected"
                pending.reviewed_by_user_id = getattr(current_user, "user_id", None)
                pending.reviewed_at = datetime.datetime.utcnow()
                pending.review_note = "Ditolak karena perubahan langsung oleh admin."

            db.session.add(
                ApprovalRequest(
                    entity_type="cashier_day",
                    entity_id=day_id,
                    action="date_change",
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
            flash("Tanggal kasir berhasil diperbarui.")
            return redirect(
                url_for(f"{cashier_blueprint}.cashier_day", date=new_date.isoformat())
            )

        db.session.add(
            ApprovalRequest(
                entity_type="cashier_day",
                entity_id=day_id,
                action="date_change",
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
            "cashier_day_update_failed",
            extra={
                "date": parsed_date.isoformat(),
                "new_date": new_date.isoformat(),
                "day_id": day_id,
                "user_id": getattr(current_user, "user_id", None),
                "purchase_count": summary.get("purchase_count"),
                "line_count": summary.get("line_count"),
            },
        )
        flash("Gagal memproses perubahan kasir.")

    return redirect(
        url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
    )


@office_bp.post("/cashier/day/<date>/cancel")
@login_required
def cashier_day_cancel(date):
    cashier_blueprint = request.blueprint or "office"
    parsed_date = _parse_iso_date(date)
    if not parsed_date:
        flash("Format tanggal tidak valid.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    request_note = (request.form.get("request_note") or "").strip()
    day_id = purchase_day_key(parsed_date)
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "cashier_day",
            ApprovalRequest.entity_id == day_id,
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
    if pending_requests and not is_privileged:
        flash("Masih ada permintaan perubahan yang menunggu approval.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
        )

    summary = get_purchase_day_summary("cashier", parsed_date)
    if summary["purchase_count"] == 0:
        flash("Data kasir tidak ditemukan.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    old_data = {
        "date": parsed_date.isoformat(),
        "total": str(summary["total"]),
        "line_count": summary["line_count"],
        "purchase_count": summary["purchase_count"],
    }
    new_data = {"request_note": request_note or None}

    try:
        if is_privileged:
            cancel_purchase_day(
                source="cashier",
                day=parsed_date,
                tx_type="cashier_expense",
                refund_type="transfer",
                refund_description=f"Refund pembatalan kasir {parsed_date.isoformat()}",
                acted_by_user_id=getattr(current_user, "user_id", None),
                refund_date=datetime.date.today(),
            )
            for pending in pending_requests:
                pending.status = "rejected"
                pending.reviewed_by_user_id = getattr(current_user, "user_id", None)
                pending.reviewed_at = datetime.datetime.utcnow()
                pending.review_note = "Ditolak karena pembatalan langsung oleh admin."

            db.session.add(
                ApprovalRequest(
                    entity_type="cashier_day",
                    entity_id=day_id,
                    action="cancel",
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
            flash("Hari kasir berhasil dibatalkan.")
            return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

        db.session.add(
            ApprovalRequest(
                entity_type="cashier_day",
                entity_id=day_id,
                action="cancel",
                old_data=old_data,
                new_data=new_data,
                status="pending",
                requested_by_user_id=getattr(current_user, "user_id", None),
            )
        )
        db.session.commit()
        flash("Permintaan pembatalan dikirim untuk approval admin.")
    except Exception:
        db.session.rollback()
        logger.exception(
            "cashier_day_cancel_failed",
            extra={
                "date": parsed_date.isoformat(),
                "day_id": day_id,
                "user_id": getattr(current_user, "user_id", None),
                "purchase_count": summary.get("purchase_count"),
                "line_count": summary.get("line_count"),
            },
        )
        flash("Gagal memproses pembatalan kasir.")

    return redirect(
        url_for(f"{cashier_blueprint}.cashier_day", date=parsed_date.isoformat())
    )


@office_bp.route("/cashier/lines/<int:line_id>/edit", methods=["GET", "POST"])
@login_required
def cashier_line_edit(line_id: int):
    cashier_blueprint = request.blueprint or "office"
    line = get_cashier_line(line_id)
    if not line:
        flash("Baris tidak ditemukan.")
        return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

    if is_carryover_row(line.get("item_name"), line.get("note")):
        flash("Baris carryover tidak bisa diedit. Perbaiki hari sebelumnya.")
        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=line.get("date").isoformat())
        )

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        amount_raw = (request.form.get("amount") or "").strip()
        request_note = (request.form.get("request_note") or "").strip()

        if not title or not amount_raw:
            flash("Judul dan jumlah wajib diisi.")
            return render_template(
                "office/cashier/edit.html",
                line=line,
                form={
                    "title": title,
                    "description": description,
                    "amount": amount_raw,
                },
                cashier_blueprint=cashier_blueprint,
            )

        try:
            amount = Decimal(normalize_money(amount_raw) or "")
        except (InvalidOperation, TypeError):
            flash("Jumlah tidak valid.")
            return render_template(
                "office/cashier/edit.html",
                line=line,
                form={
                    "title": title,
                    "description": description,
                    "amount": amount_raw,
                },
                cashier_blueprint=cashier_blueprint,
            )

        if amount <= 0:
            flash("Jumlah harus lebih dari 0.")
            return render_template(
                "office/cashier/edit.html",
                line=line,
                form={
                    "title": title,
                    "description": description,
                    "amount": amount_raw,
                },
                cashier_blueprint=cashier_blueprint,
            )

        pending_exists = (
            db.session.query(ApprovalRequest)
            .filter(
                ApprovalRequest.entity_type == "cashier_line",
                ApprovalRequest.entity_id == line_id,
                ApprovalRequest.status == "pending",
            )
            .first()
        )
        if pending_exists and getattr(current_user, "role", None) == "cashier":
            flash("Masih ada permintaan perubahan yang menunggu approval.")
            return redirect(
                url_for(f"{cashier_blueprint}.cashier_day", date=line.get("date").isoformat())
            )

        old_data = {
            "title": line.get("item_name"),
            "description": line.get("note"),
            "amount": str(line.get("price")),
        }
        new_data = {
            "title": title,
            "description": description or None,
            "amount": str(amount),
            "request_note": request_note or None,
        }

        is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
        try:
            if is_privileged:
                line_obj = (
                    db.session.query(PurchaseLine)
                    .join(Purchase, Purchase.purchase_id == PurchaseLine.purchase_id)
                    .filter(
                        PurchaseLine.line_id == line_id,
                        Purchase.source == "cashier",
                    )
                    .first()
                )
                if not line_obj:
                    flash("Baris tidak ditemukan.")
                    return redirect(url_for(f"{cashier_blueprint}.cashier_dashboard"))

                line_obj.item_name = title
                line_obj.note = description or None
                line_obj.price = amount
                line_obj.qty = 1

                db.session.add(
                    ApprovalRequest(
                        entity_type="cashier_line",
                        entity_id=line_id,
                        action="update",
                        old_data=old_data,
                        new_data=new_data,
                        status="approved",
                        requested_by_user_id=getattr(current_user, "user_id", None),
                        reviewed_by_user_id=getattr(current_user, "user_id", None),
                        reviewed_at=datetime.datetime.utcnow(),
                        review_note=request_note or None,
                    )
                )

                total_amount = get_cashier_wallet_total(line["purchase_id"])
                update_cashier_wallet_tx(line["purchase_id"], total_amount)

                db.session.commit()
                flash("Baris kasir diperbarui.")
            else:
                db.session.add(
                    ApprovalRequest(
                        entity_type="cashier_line",
                        entity_id=line_id,
                        action="update",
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
            flash("Gagal menyimpan perubahan.")

        return redirect(
            url_for(f"{cashier_blueprint}.cashier_day", date=line.get("date").isoformat())
        )

    form = {
        "title": line.get("item_name") or "",
        "description": line.get("note") or "",
        "amount": str(line.get("price")) if line.get("price") is not None else "",
    }
    return render_template(
        "office/cashier/edit.html",
        line=line,
        form=form,
        cashier_blueprint=cashier_blueprint,
    )
