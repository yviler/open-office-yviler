import datetime as dt
from decimal import Decimal, InvalidOperation
from utils.input_parsers import normalize_money

from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required

from utils.db.wallet import (
    get_active_wallet_list,
    get_wallet,
    hasSufficientBalance,
    isWalletValid,
    transferBalanceWalletToWallet,
    getWalletTransactions,
    getWalletBalanceBefore,
)
from . import office_bp


@office_bp.route("/wallet", methods=["GET"])
@login_required
def wallet_dashboard():
    wallets = get_active_wallet_list() or []
    selected_wallet_id = None
    wallet_raw = request.args.get("wallet_id")
    if wallet_raw:
        try:
            selected_wallet_id = int(wallet_raw)
        except (TypeError, ValueError):
            selected_wallet_id = None
    if not selected_wallet_id:
        selected_wallet_id = wallets[0]["wallet_id"] if wallets else None

    wallet = get_wallet(selected_wallet_id) if selected_wallet_id else None
    if not wallet:
        flash("Dompet tidak ditemukan.")
        return render_template(
            "office/wallet.html",
            wallet=None,
            wallets=wallets,
            transactions=[],
            total_in=Decimal(0),
            total_out=Decimal(0),
            opening_balance=Decimal(0),
            closing_balance=Decimal(0),
            start_date=None,
            end_date=None,
            selected_wallet_id=None,
        )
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

    transactions = getWalletTransactions(
        selected_wallet_id, start_date=start_date, end_date=end_date
    )
    total_in = sum(tx["amount"] for tx in transactions if tx["direction"] == "in")
    total_out = sum(
        tx["amount"] for tx in transactions if tx["direction"] == "out"
    )
    net_change = total_in - total_out
    opening_balance = Decimal(0)
    if wallet and wallet.get("track_balance"):
        opening_balance = Decimal(getWalletBalanceBefore(selected_wallet_id, start_date))
    closing_balance = opening_balance + net_change

    return render_template(
        "office/wallet.html",
        wallet=wallet,
        wallets=wallets,
        transactions=transactions,
        total_in=total_in,
        total_out=total_out,
        opening_balance=opening_balance,
        closing_balance=closing_balance,
        start_date=start_date,
        end_date=end_date,
        today=today,
        selected_wallet_id=selected_wallet_id,
    )


@office_bp.post("/wallet/transfer")
@login_required
def wallet_transfer():
    from_wallet_raw = request.form.get("from_wallet")
    to_wallet_raw = request.form.get("to_wallet")
    date_raw = request.form.get("tx_date")
    amount_raw = request.form.get("amount")
    note = request.form.get("description") or ""

    try:
        from_wallet_id = int(from_wallet_raw)
        to_wallet_id = int(to_wallet_raw)
        tx_date = dt.date.fromisoformat(date_raw) if date_raw else None
        amount = Decimal(normalize_money(amount_raw) or "")
    except (TypeError, ValueError, InvalidOperation):
        flash("Input transfer tidak valid.")
        return redirect(url_for("office.wallet_dashboard"))

    if not tx_date:
        flash("Tanggal transfer belum dipilih.")
        return redirect(url_for("office.wallet_dashboard"))

    if amount <= 0:
        flash("Jumlah transfer harus lebih dari 0.")
        return redirect(url_for("office.wallet_dashboard"))

    if not isWalletValid(from_wallet_id) or not isWalletValid(to_wallet_id):
        flash("Dompet asal/tujuan tidak valid atau tidak aktif.")
        return redirect(url_for("office.wallet_dashboard"))

    if from_wallet_id == to_wallet_id:
        flash("Dompet asal dan tujuan tidak boleh sama.")
        return redirect(url_for("office.wallet_dashboard"))

    if not hasSufficientBalance(from_wallet_id, amount):
        flash("Saldo dompet asal tidak mencukupi.")
        return redirect(url_for("office.wallet_dashboard"))

    try:
        transferBalanceWalletToWallet(
            tx_date=tx_date,
            from_wallet_id=from_wallet_id,
            to_wallet_id=to_wallet_id,
            amount=amount,
            note=note,
        )
        flash("Transfer berhasil disimpan.")
    except Exception:
        flash("Transfer gagal disimpan.")

    return redirect(url_for("office.wallet_dashboard"))
