from . import admin_bp
from flask import render_template, request, Response, redirect, url_for, flash, current_app
from flask_login import login_required, current_user
import datetime as dt
from app import db
from utils.db.wallet import (
    get_wallet_list, 
    get_wallet,
    create_wallet, 
    delete_wallet, 
    isWalletValid,
    getWalletName,
    hasSufficientBalance,
    toggleWalletActiveStatus,
    walletExist,
    updateWallet,
    transferBalanceWalletToWallet,
    getWalletTransactions,
    getWalletBalanceBefore,
    get_active_wallet_list
    )
from decimal import Decimal, InvalidOperation
from utils.input_parsers import normalize_money
from app.models.office.vendors import Bill, BillPayment, Vendor
from app.models.office.wallets import WalletTransaction

_REIMBURSE_NOTE = "needs_reimburse"


def _require_wallet_admin():
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses dibatasi untuk admin/manager.")
        return False
    return True

@admin_bp.route("/wallet", methods=["GET"])
@login_required
def wallet_dashboard():
    wallets = get_active_wallet_list() or []
    tx_date = dt.date.today()

    wallet_names = {wallet["wallet_id"]: wallet["name"] for wallet in wallets}
    
    planned_rows = (
        db.session.query(BillPayment, Bill, Vendor)
        .join(Bill, Bill.bill_id == BillPayment.bill_id)
        .outerjoin(Vendor, Vendor.vendor_id == Bill.vendor_id)
        .filter(BillPayment.note == "planned_wallet")
        .filter(BillPayment.amount == 0)
        .filter(Bill.status == "unpaid")
        .order_by(Bill.bill_date.asc())
        .all()
    )
    planned_bills = [
        {
            "bill_id": bill.bill_id,
            "bill_date": bill.bill_date,
            "description": bill.description,
            "amount": bill.amount,
            "vendor_name": vendor.name if vendor else "-",
            "wallet_name": wallet_names.get(payment.wallet_id, "-"),
        }
        for payment, bill, vendor in planned_rows
    ]

    return render_template(
        "admin/wallet/wallet.html",
        wallets = wallets,
        tx_date = tx_date,
        planned_bills = planned_bills,
    )

@admin_bp.route("/wallet/create", methods=["GET", "POST"])
@login_required
def wallet_create():
    if request.method == "POST":
        wallet_name = request.form.get("name")
        wallet_kind = request.form.get("kind")
        track_balance = request.form.get("track_balance") == "on"
        note = request.form.get("note")
        
        create_wallet(
            name=wallet_name,
            kind=wallet_kind,
            track_balance=track_balance if track_balance else False,
            note=note
        )

        return redirect(url_for("admin.wallet_dashboard"))
    return render_template("admin/wallet/create_wallet.html")

@admin_bp.route("/wallet/<int:wallet_id>/delete", methods=["POST"])
@login_required
def wallet_delete(wallet_id: int):
    if request.method == "POST":
        delete_wallet(
            wallet_id=wallet_id
        )
    return redirect(url_for("admin.wallet_manage"))

@admin_bp.route("/wallet/manage", methods=["GET", "POST"])
@login_required
def wallet_manage():
    wallets = get_wallet_list() or []
    return render_template(
        "admin/wallet/manage_wallet.html",
        wallets=wallets 
        )

@admin_bp.route("/wallet/transactions", methods=["GET", "POST"])
@login_required
def wallet_transfer():
    if request.method == "POST":
        wallet_from_raw = request.form.get("from_wallet")
        wallet_to_raw = request.form.get("to_wallet")
        date_raw = request.form.get("tx_date")
        amount_raw = request.form.get("amount")
        try:
            wallet_from = int(wallet_from_raw)
            wallet_to = int(wallet_to_raw)
            date = dt.date.fromisoformat(date_raw) if date_raw else None
            amount = Decimal(normalize_money(amount_raw) or "")
        except (TypeError, ValueError, InvalidOperation):
            flash("Input transfer tidak valid.")
            return redirect(url_for("admin.wallet_dashboard"))
        if not date:
            flash("Tanggal transfer belum dipilih.")
            return redirect(url_for("admin.wallet_dashboard"))
        if amount <= 0:
            flash("Jumlah transfer harus lebih dari 0.")
            return redirect(url_for("admin.wallet_dashboard"))

        note = request.form.get("description")
        wallet_from_name = getWalletName(wallet_from)
        wallet_to_name = getWalletName(wallet_to)
                
        if (not isWalletValid(wallet_from) or not isWalletValid(wallet_to)):
            flash("Setidaknya salah satu dompet tidak valid.")  
            return redirect(url_for("admin.wallet_dashboard"))
        
        if (wallet_from == wallet_to):
            flash("Dompet asal dan tujuan tidak boleh sama.")
            return redirect(url_for("admin.wallet_dashboard"))
        
        if (not hasSufficientBalance(wallet_from, amount)):
            flash(f"Dompet '{wallet_from_name}' tidak memiliki saldo yang cukup untuk melakukan transfer sejumlah '{amount}'.")
            return redirect(url_for("admin.wallet_dashboard"))
        try: 
            transferBalanceWalletToWallet(
                tx_date=date, 
                from_wallet_id=wallet_from, 
                to_wallet_id=wallet_to,
                amount=amount,
                note=note            
            )
            flash(f"Transaksi dari'{wallet_from_name}' ke '{wallet_to_name}' sejumlah '{amount}' berhasil" )
        except Exception:
            current_app.logger.exception("Transfer gagal")
            flash("Ada error saat transfer, cek ulang data dan ulangi transaksi")

    return redirect(url_for("admin.wallet_dashboard"))


@admin_bp.post("/wallet/reimburse")
@login_required
def wallet_reimburse():
    payment_id_raw = request.form.get("payment_id")
    from_wallet_raw = request.form.get("from_wallet_id")

    try:
        payment_id = int(payment_id_raw)
        from_wallet_id = int(from_wallet_raw)
    except (TypeError, ValueError):
        flash("Input reimburse tidak valid.")
        return redirect(url_for("admin.wallet_dashboard"))

    if not isWalletValid(from_wallet_id):
        flash("Dompet sumber reimburse belum dipilih atau tidak aktif.")
        return redirect(url_for("admin.wallet_dashboard"))

    row = (
        db.session.query(BillPayment, Bill)
        .join(Bill, Bill.bill_id == BillPayment.bill_id)
        .filter(BillPayment.payment_id == payment_id)
        .first()
    )
    if not row:
        flash("Data pembayaran tidak ditemukan.")
        return redirect(url_for("admin.wallet_dashboard"))

    payment, bill = row
    if not (payment.note or "").startswith(_REIMBURSE_NOTE):
        flash("Pembayaran ini tidak perlu reimburse.")
        return redirect(url_for("admin.wallet_dashboard"))

    if payment.reimbursed_at is not None:
        flash("Pembayaran ini sudah direimburse.")
        return redirect(url_for("admin.wallet_dashboard"))

    to_wallet_id = payment.wallet_id
    if not walletExist(to_wallet_id):
        flash("Dompet tujuan reimburse tidak valid.")
        return redirect(url_for("admin.wallet_dashboard"))
    if from_wallet_id == to_wallet_id:
        flash("Dompet sumber dan tujuan reimburse tidak boleh sama.")
        return redirect(url_for("admin.wallet_dashboard"))

    amount = payment.amount
    if amount is None or amount <= 0:
        flash("Jumlah reimburse tidak valid.")
        return redirect(url_for("admin.wallet_dashboard"))

    if not hasSufficientBalance(from_wallet_id, amount):
        flash("Saldo dompet sumber tidak mencukupi.")
        return redirect(url_for("admin.wallet_dashboard"))

    description = bill.description or f"Reimburse bill {bill.bill_id}"
    try:
        with db.session.begin_nested():
            tx = WalletTransaction(
                tx_date=dt.date.today(),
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
            payment.reimbursed_at = dt.datetime.utcnow()
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Reimburse gagal disimpan.")
        return redirect(url_for("admin.wallet_dashboard"))

    flash("Reimburse berhasil disimpan.")
    return redirect(url_for("admin.wallet_dashboard"))

@admin_bp.post("/wallet/reimburse/cancel")
@login_required
def wallet_reimburse_cancel():
    if not _require_wallet_admin():
        return redirect(url_for("admin.wallet_dashboard"))

    payment_id_raw = request.form.get("payment_id")
    try:
        payment_id = int(payment_id_raw)
    except (TypeError, ValueError):
        flash("Input batal reimburse tidak valid.")
        return redirect(url_for("admin.wallet_dashboard"))

    payment = (
        db.session.query(BillPayment)
        .filter(BillPayment.payment_id == payment_id)
        .first()
    )
    if not payment:
        flash("Data pembayaran tidak ditemukan.")
        return redirect(url_for("admin.wallet_dashboard"))

    note = (payment.note or "")
    if not note.startswith(_REIMBURSE_NOTE):
        flash("Pembayaran ini tidak perlu reimburse.")
        return redirect(url_for("admin.wallet_dashboard"))

    if payment.reimbursed_at is not None:
        flash("Pembayaran ini sudah direimburse.")
        return redirect(url_for("admin.wallet_dashboard"))

    updated_note = note[len(_REIMBURSE_NOTE):].lstrip(" :")
    payment.note = updated_note or None

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        flash("Gagal membatalkan reimburse.")
        return redirect(url_for("admin.wallet_dashboard"))

    flash("Reimburse berhasil dibatalkan.")
    return redirect(url_for("admin.wallet_dashboard"))

@admin_bp.route("/wallet/<int:wallet_id>/toggle", methods=["POST"])
@login_required
def wallet_toggle(wallet_id: int):
    if request.method == "POST":
        wallet_id = wallet_id
        if not walletExist(wallet_id):
            flash("Dompet tidak valid.")
            return redirect(url_for("admin.wallet_manage"))
        toggleWalletActiveStatus(wallet_id)
    return redirect(url_for("admin.wallet_manage"))
        
@admin_bp.route("/wallet/<int:wallet_id>/update", methods=["GET", "POST"])
@login_required
def wallet_update(wallet_id: int):
    if request.method == "POST":
        wallet_id = wallet_id
        if not walletExist(wallet_id):
            flash("Dompet tidak valid.")
            return redirect(url_for("admin.wallet_manage"))
        
        nameOld = getWalletName(wallet_id)
        
        name = request.form.get("name")
        type = request.form.get("kind")
        trackBalance = request.form.get("track_balance") == "on"
        note = request.form.get("note")
        toggleActive = request.form.get("is_active")
        
        updateWallet(
            wallet_id=wallet_id,
            name=name,
            kind=type,
            track_balance=trackBalance,
            note=note,
            toggle_active=toggleActive
        )
        
        flash(f"Dompet '{wallet_id}' dengan nama '{nameOld}' berhasil diperbarui.")
    
    return redirect(url_for("admin.wallet_manage"))

@admin_bp.route("/wallet/<int:wallet_id>/history", methods=["GET"])
@login_required
def wallet_history(wallet_id: int):
    wallet = get_wallet(wallet_id)
    if not wallet:
        flash("Dompet tidak ditemukan.")
        return redirect(url_for("admin.wallet_dashboard"))

    today = dt.date.today()
    default_start = today - dt.timedelta(days=30)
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

    transactions = getWalletTransactions(wallet_id, start_date=start_date, end_date=end_date)
    total_in = sum(tx["amount"] for tx in transactions if tx["direction"] == "in")
    total_out = sum(tx["amount"] for tx in transactions if tx["direction"] == "out")
    net_change = total_in - total_out

    opening_balance = Decimal(0)
    if wallet.get("track_balance"):
        opening_balance = Decimal(getWalletBalanceBefore(wallet_id, start_date))
    closing_balance = opening_balance + net_change

    return render_template(
        "admin/wallet/history.html",
        wallet=wallet,
        transactions=transactions,
        total_in=total_in,
        total_out=total_out,
        net_change=net_change,
        opening_balance=opening_balance,
        closing_balance=closing_balance,
        start_date=start_date,
        end_date=end_date,
    )
