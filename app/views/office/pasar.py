import datetime
import io
import logging
from decimal import Decimal

import pandas as pd
from flask import Response, render_template, request, flash, redirect, url_for
from flask_login import login_required, current_user

from app import db
from app.models.office.approvals import ApprovalRequest
from utils.db.pasar import (
    record_market_purchase,
    getMarketRow,
    pastMarketPurhaseGroups,
    getMarketDraft,
    saveMarketDraft,
    clearMarketDraft,
)
from utils.purchase_days import (
    day_key as purchase_day_key,
    get_purchase_day_summary,
    move_purchase_day,
    cancel_purchase_day,
)
from utils.db.wallet import (
    get_wallet_list,
    getWalletBalance,
    getWalletIdByName,
    hasSufficientBalance,
    isWalletValid,
)
from utils.input_parsers import normalize_decimal, normalize_money
from . import office_bp

logger = logging.getLogger(__name__)
def _load_wallet_options():
    wallets = [wallet for wallet in get_wallet_list() if wallet["is_active"]]
    default_wallet_id = getWalletIdByName("Office")
    if default_wallet_id is None and wallets:
        default_wallet_id = wallets[0]["wallet_id"]
    return wallets, default_wallet_id

def _parse_wallet_id(raw_value, default_wallet_id):
    if raw_value:
        try:
            return int(raw_value)
        except ValueError:
            return None
    return default_wallet_id

def _parse_purchase_date(raw_value, fallback_date):
    if not raw_value:
        return fallback_date, None
    try:
        return datetime.date.fromisoformat(raw_value), None
    except ValueError:
        return fallback_date, "Format tanggal tidak valid."

def _calculate_total(rows: list) -> Decimal:
    return sum((row[2] * row[3] for row in rows), Decimal("0"))

def _render_input(
    *,
    today,
    purchase_date,
    rows,
    global_note,
    wallets,
    selected_wallet_id,
):
    purchase_date = purchase_date or today
    return render_template(
        "office/pasar/input.html",
        today=today,
        purchase_date=purchase_date,
        purchase_date_iso=purchase_date.isoformat(),
        rows=rows,
        global_note=global_note or "",
        wallets=wallets,
        selected_wallet_id=selected_wallet_id,
    )

def _render_upload(
    *,
    today,
    wallets,
    selected_wallet_id,
    global_note,
    purchase_date_raw,
):
    return render_template(
        "office/pasar/upload.html",
        preview_purchase=None,
        today=today,
        recent_purchases=None,
        wallets=wallets,
        selected_wallet_id=selected_wallet_id,
        global_note=global_note,
        purchase_date=purchase_date_raw,
    )

@office_bp.route("/pasar", methods=["GET"])
@login_required
def pasar_dashboard():
    today = datetime.date.today()
    today_iso = today.isoformat()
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
    office_wallet_id = getWalletIdByName("Office")
    office_balance = getWalletBalance(office_wallet_id) if office_wallet_id else None
    daily_totals = {}
    recent_rows = pastMarketPurhaseGroups(
        None, start_date=start_date, end_date=end_date
    )
    for row in recent_rows:
        row_date = row["date"]
        row_total = float(row.get("total") or 0)
        daily_totals[row_date] = daily_totals.get(row_date, 0) + row_total
    chart_daily = [
        {"date": day.isoformat(), "total": total}
        for day, total in sorted(daily_totals.items())
    ]
    return render_template(
        "office/pasar/dashboard.html", 
        today=today_iso,
        office_balance=office_balance,
        recent=recent_rows,
        start_date=start_date,
        end_date=end_date,
        chart_daily=chart_daily,
        )

@office_bp.route("/pasar/upload", methods=["GET", "POST"])
@login_required
def pasar_upload():
    today = datetime.date.today()
    wallets, default_wallet_id = _load_wallet_options()
    selected_wallet_id = default_wallet_id
    global_note = ""
    purchase_date_raw = None
    
    if request.method == "POST":
        global_note = request.form.get("global_note") or ""
        purchase_date_raw = request.form.get("purchase_date")
        wallet_id_raw = request.form.get("wallet_id")
        wallet_id = _parse_wallet_id(wallet_id_raw, default_wallet_id)
        selected_wallet_id = wallet_id
        file = request.files.get("file")
        if not file or file.filename == "":
            flash("File tidak tercantum")
            return _render_upload(
                today=today,
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
                global_note=global_note,
                purchase_date_raw=purchase_date_raw,
            )
        try:
            df = pd.read_excel(file)
            rows = df.values.tolist()
            finalRow = []
            purchase_date, date_error = _parse_purchase_date(
                purchase_date_raw, today
            )
            if date_error:
                flash(date_error)
                return _render_upload(
                    today=today,
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                    global_note=global_note,
                    purchase_date_raw=purchase_date_raw,
                )
            for idx, r in enumerate(rows, start=1):
                if len(r) < 4:
                    flash(f"Row {idx} kurang kolom.")
                    return _render_upload(
                        today=today,
                        wallets=wallets,
                        selected_wallet_id=selected_wallet_id,
                        global_note=global_note,
                        purchase_date_raw=purchase_date_raw,
                    )
                if pd.isna(r[0]) or pd.isna(r[1]) or pd.isna(r[2]) or pd.isna(r[3]):
                    flash(f"Row {idx} kosong.")
                    return _render_upload(
                        today=today,
                        wallets=wallets,
                        selected_wallet_id=selected_wallet_id,
                        global_note=global_note,
                        purchase_date_raw=purchase_date_raw,
                    )
                note_value = ""
                if len(r) > 5 and not pd.isna(r[5]):
                    note_value = r[5]
                try:
                    qty_dec = Decimal(normalize_decimal(r[2]) or "")
                    price_dec = Decimal(normalize_money(r[3]) or "")
                except Exception:
                    flash(f"Row {idx} qty/harga tidak valid.")
                    return _render_upload(
                        today=today,
                        wallets=wallets,
                        selected_wallet_id=selected_wallet_id,
                        global_note=global_note,
                        purchase_date_raw=purchase_date_raw,
                    )
                finalRow.append([r[0], r[1], qty_dec, price_dec, note_value])
            
            category_id = None

            if not finalRow:
                flash("Data kosong, upload dibatalkan.")
                return _render_upload(
                    today=today,
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                    global_note=global_note,
                    purchase_date_raw=purchase_date_raw,
                )

            if not wallet_id or not isWalletValid(wallet_id):
                flash("Dompet belum dipilih atau tidak aktif.")
                return _render_upload(
                    today=today,
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                    global_note=global_note,
                    purchase_date_raw=purchase_date_raw,
                )

            total_amount = _calculate_total(finalRow)
            if total_amount <= 0:
                flash("Total belanja harus lebih dari 0.")
                return _render_upload(
                    today=today,
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                    global_note=global_note,
                    purchase_date_raw=purchase_date_raw,
                )

            if not hasSufficientBalance(wallet_id, total_amount):
                flash("Saldo dompet tidak mencukupi.")
                return _render_upload(
                    today=today,
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                    global_note=global_note,
                    purchase_date_raw=purchase_date_raw,
                )
            
            clearMarketDraft(purchase_date)
            record_market_purchase(
                purchase_date=purchase_date,
                item_rows=finalRow,
                category_id=category_id,
                wallet_id=wallet_id,
                total_amount=total_amount,
                note=global_note,
            )
        
            flash("item berhasil terinput")

            return redirect(url_for("office.pasar_dashboard"))
        
        except Exception:
            flash("Ada error saat memproses file.")
            return _render_upload(
                today=today,
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
                global_note=global_note,
                purchase_date_raw=purchase_date_raw,
            )
    
    return _render_upload(
        today=today,
        wallets=wallets,
        selected_wallet_id=selected_wallet_id,
        global_note=global_note,
        purchase_date_raw=purchase_date_raw,
    )


@office_bp.route("/pasar/input", methods=["GET", "POST"])
@login_required
def pasar_input():
    today = datetime.date.today()
    wallets, default_wallet_id = _load_wallet_options()
    selected_wallet_id = default_wallet_id
    rows = []
    current_rows = []
    global_note = ""
    purchase_date_raw = request.values.get("purchase_date")
    purchase_date, date_error = _parse_purchase_date(purchase_date_raw, today)
    if date_error and request.method == "GET":
        flash(date_error)
    if request.method == "GET":
        draft = getMarketDraft(purchase_date)
        if draft:
            rows = draft.get("rows") or []
            global_note = draft.get("note") or ""
    if request.method == "POST":
        purchase_date_raw = request.form.get("purchase_date")
        purchase_date, date_error = _parse_purchase_date(purchase_date_raw, today)
        if date_error:
            flash(date_error)
            return _render_input(
                today=today,
                purchase_date=today,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
            )
        wallet_id_raw = request.form.get("wallet_id")
        wallet_id = _parse_wallet_id(wallet_id_raw, default_wallet_id)
        selected_wallet_id = wallet_id
        item_names = request.form.getlist("item_name")
        units = request.form.getlist("unit")
        qtys = request.form.getlist("qty")
        prices = request.form.getlist("price")
        notes = request.form.getlist("note")
        global_note = request.form.get("global_note") or ""
        for name,unit,qty,price,note in zip(item_names, units, qtys, prices, notes):
            if not name and not qty and not price and not note:
                continue
            if not qty or not price:
                flash ("qty dan harga harus ada")
                current_rows.append((name, unit, qty or None, price or None, note))
                return _render_input(
                    today=today,
                    purchase_date=purchase_date,
                    rows=current_rows,
                    global_note=global_note or "",
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                )
            try:
                qty_dec = Decimal(normalize_decimal(qty) or "")
                price_dec = Decimal(normalize_money(price) or "")
            except Exception:
                flash("qty dan harga harus nomor")
                return _render_input(
                    today=today,
                    purchase_date=purchase_date,
                    rows=current_rows,
                    global_note=global_note or "",
                    wallets=wallets,
                    selected_wallet_id=selected_wallet_id,
                )
            rows.append((name, unit, qty_dec, price_dec, note))
            current_rows = rows
            
        category_id = None

        if not rows:
            flash ("Kosong, isi sebelum submit")
            return redirect(
                url_for("office.pasar_input", purchase_date=purchase_date.isoformat())
            )

        total_amount = _calculate_total(rows)
        if total_amount <= 0:
            flash("Total belanja harus lebih dari 0.")
            return _render_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
            )

        if not wallet_id or not isWalletValid(wallet_id):
            flash("Dompet belum dipilih atau tidak aktif.")
            return _render_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
            )

        if not hasSufficientBalance(wallet_id, total_amount):
            flash("Saldo dompet tidak mencukupi.")
            return _render_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=selected_wallet_id,
            )
        
        clearMarketDraft(purchase_date)
        record_market_purchase(
            purchase_date=purchase_date,
            item_rows=rows,
            category_id=category_id,
            wallet_id=wallet_id,
            total_amount=total_amount,
            note=global_note,
        )
        
        flash("item berhasil terinput")

        return redirect(url_for("office.pasar_dashboard"))
                        
    return _render_input(
        today=today,
        purchase_date=purchase_date,
        rows=rows,
        global_note=global_note or "",
        wallets=wallets,
        selected_wallet_id=selected_wallet_id,
    )

@office_bp.post("/pasar/save/draft")
@login_required
def pasar_save_draft():
    today = datetime.date.today()
    wallets, default_wallet_id = _load_wallet_options()
    item_names = request.form.getlist("item_name")
    units = request.form.getlist("unit")
    qtys = request.form.getlist("qty")
    prices = request.form.getlist("price")
    notes = request.form.getlist("note")
    global_note = request.form.get("global_note") or ""
    purchase_date_raw = request.form.get("purchase_date")
    purchase_date, date_error = _parse_purchase_date(purchase_date_raw, today)
    if date_error:
        flash(date_error)
        return redirect(url_for("office.pasar_input"))
    wallet_id_raw = request.form.get("wallet_id")
    wallet_id = _parse_wallet_id(wallet_id_raw, default_wallet_id)

    rows = []
    current_rows = []
    for name, unit, qty, price, note in zip(item_names, units, qtys, prices, notes):
        if not name and not qty and not price and not note:
            continue
        if not qty or not price or not name or not unit:
            flash("Draft butuh nama, satuan, qty, dan harga.")
            current_rows.append((name, unit, qty or None, price or None, note))
            return _render_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=wallet_id,
            )
        try:
            qty_dec = Decimal(normalize_decimal(qty) or "")
            price_dec = Decimal(normalize_money(price) or "")
        except Exception:
            flash("Qty dan harga harus nomor.")
            return _render_input(
                today=today,
                purchase_date=purchase_date,
                rows=current_rows,
                global_note=global_note or "",
                wallets=wallets,
                selected_wallet_id=wallet_id,
            )
        rows.append((name, unit, qty_dec, price_dec, note))
        current_rows = rows

    if not rows:
        flash("Draft kosong, isi sebelum simpan.")
        return redirect(
            url_for("office.pasar_input", purchase_date=purchase_date.isoformat())
        )

    saveMarketDraft(purchase_date, rows, global_note or "")
    flash("Draft berhasil disimpan.")
    return redirect(
        url_for("office.pasar_input", purchase_date=purchase_date.isoformat())
    )

@office_bp.get("/pasar/day", defaults={"date": None})
@office_bp.get("/pasar/day/<date>")
@login_required
def pasar_day(date=None):
    date_value = date
    if not date_value:
        date_value = request.args.get("date")
        if not date_value:
            flash("Tanggal belum dipilih.")
            return redirect(url_for("office.pasar_dashboard"))
        return redirect(url_for("office.pasar_day", date=date_value))

    try:
        parsed_date = datetime.date.fromisoformat(date_value)
    except ValueError:
        flash("Format tanggal tidak valid.")
        return redirect(url_for("office.pasar_dashboard"))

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
        "office/pasar/day.html",
        rows=rows,
        view_date=parsed_date,
        day_pending=day_pending,
        is_privileged=is_privileged,
        pasar_blueprint=request.blueprint or "office",
    )


@office_bp.post("/pasar/day/<date>/update")
@login_required
def pasar_day_update(date):
    pasar_blueprint = request.blueprint or "office"
    try:
        parsed_date = datetime.date.fromisoformat(date)
    except ValueError:
        flash("Format tanggal tidak valid.")
        return redirect(url_for(f"{pasar_blueprint}.pasar_dashboard"))

    new_date_raw = request.form.get("new_date")
    request_note = (request.form.get("request_note") or "").strip()
    try:
        new_date = datetime.date.fromisoformat(new_date_raw)
    except (TypeError, ValueError):
        flash("Tanggal baru tidak valid.")
        return redirect(
            url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
        )

    if new_date == parsed_date:
        flash("Tanggal baru sama dengan tanggal sebelumnya.")
        return redirect(
            url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
        )

    day_id = purchase_day_key(parsed_date)
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "pasar_day",
            ApprovalRequest.entity_id == day_id,
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
    if pending_requests and not is_privileged:
        flash("Masih ada permintaan perubahan yang menunggu approval.")
        return redirect(
            url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
        )

    summary = get_purchase_day_summary("market", parsed_date)
    if summary["purchase_count"] == 0:
        flash("Data belanja pasar tidak ditemukan.")
        return redirect(url_for(f"{pasar_blueprint}.pasar_dashboard"))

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
                source="market",
                old_date=parsed_date,
                new_date=new_date,
                tx_type="pasar",
            )
            for pending in pending_requests:
                pending.status = "rejected"
                pending.reviewed_by_user_id = getattr(current_user, "user_id", None)
                pending.reviewed_at = datetime.datetime.utcnow()
                pending.review_note = "Ditolak karena perubahan langsung oleh admin."

            db.session.add(
                ApprovalRequest(
                    entity_type="pasar_day",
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
            flash("Tanggal pasar berhasil diperbarui.")
            return redirect(
                url_for(f"{pasar_blueprint}.pasar_day", date=new_date.isoformat())
            )

        db.session.add(
            ApprovalRequest(
                entity_type="pasar_day",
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
            "pasar_day_update_failed",
            extra={
                "date": parsed_date.isoformat(),
                "new_date": new_date.isoformat(),
                "day_id": day_id,
                "user_id": getattr(current_user, "user_id", None),
                "purchase_count": summary.get("purchase_count"),
                "line_count": summary.get("line_count"),
            },
        )
        flash("Gagal memproses perubahan pasar.")

    return redirect(
        url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
    )


@office_bp.post("/pasar/day/<date>/cancel")
@login_required
def pasar_day_cancel(date):
    pasar_blueprint = request.blueprint or "office"
    try:
        parsed_date = datetime.date.fromisoformat(date)
    except ValueError:
        flash("Format tanggal tidak valid.")
        return redirect(url_for(f"{pasar_blueprint}.pasar_dashboard"))

    request_note = (request.form.get("request_note") or "").strip()
    day_id = purchase_day_key(parsed_date)
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "pasar_day",
            ApprovalRequest.entity_id == day_id,
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
    if pending_requests and not is_privileged:
        flash("Masih ada permintaan perubahan yang menunggu approval.")
        return redirect(
            url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
        )

    summary = get_purchase_day_summary("market", parsed_date)
    if summary["purchase_count"] == 0:
        flash("Data belanja pasar tidak ditemukan.")
        return redirect(url_for(f"{pasar_blueprint}.pasar_dashboard"))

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
                source="market",
                day=parsed_date,
                tx_type="pasar",
                refund_type="transfer",
                refund_description=f"Refund pembatalan pasar {parsed_date.isoformat()}",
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
                    entity_type="pasar_day",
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
            flash("Hari pasar berhasil dibatalkan.")
            return redirect(url_for(f"{pasar_blueprint}.pasar_dashboard"))

        db.session.add(
            ApprovalRequest(
                entity_type="pasar_day",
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
            "pasar_day_cancel_failed",
            extra={
                "date": parsed_date.isoformat(),
                "day_id": day_id,
                "user_id": getattr(current_user, "user_id", None),
                "purchase_count": summary.get("purchase_count"),
                "line_count": summary.get("line_count"),
            },
        )
        flash("Gagal memproses pembatalan pasar.")

    return redirect(
        url_for(f"{pasar_blueprint}.pasar_day", date=parsed_date.isoformat())
    )

@office_bp.route("/pasar/budget/new", methods=["GET", "POST"])
@login_required
def pasar_budget_new():
    return Response("Pasar budget new placeholder (TODO)", mimetype="text/plain")

@office_bp.route("/pasar/template", methods=["GET"])
@login_required
def pasar_template():
    df = pd.DataFrame(columns=["item_name", "unit", "qty", "price", "total", "note"])
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="pasar")
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=pasar_template.xlsx"},
    )
