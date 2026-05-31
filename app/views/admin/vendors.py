import datetime
from decimal import Decimal
from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user

from app import db
from app.models.office.vendors import Vendor
from . import admin_bp
from utils.db.vendors import (
    getVendorList,
    getActiveVendorList,
    getVendorData,
    vendor_outstanding_amount,
    sync_vendor_items_from_order_lines,
    get_vendor_items,
    get_vendor_bills,
    get_vendor_order_lines,
    get_vendor_unpaid_order_lines,
    delete_vendor_unpaid_orders,
    update_vendor_item_group,
    get_vendor_stock_groups,
    update_vendor_items_group_by_match,
)
from utils.db.wallet import get_wallet_list, isWalletValid, hasSufficientBalance
from utils.vendor_payment_utils import (
    get_vendor_payment_summary,
    get_vendor_payment_sessions,
    parse_vendor_payment_amount,
    settle_vendor_bulk_payment,
    void_vendor_bulk_payment_session,
)
from utils.vendor_price_report import build_vendor_price_report

@admin_bp.get("/vendors")
@login_required
def vendors_dashboard():
    vendors = getVendorList()
    unpaid_total = Decimal("0")
    for vendor in vendors:
        outstanding = vendor_outstanding_amount(vendor["vendor_id"])
        vendor["unpaid_total"] = outstanding
        unpaid_total += outstanding or Decimal("0")

    active_vendors = getActiveVendorList()

    return render_template(
        "admin/vendors/dashboard.html",
        vendors=vendors,
        total_vendors=len(vendors),
        active_vendors=len(active_vendors),
        unpaid_total=unpaid_total,
    )


@admin_bp.get("/vendors/<int:vendor_id>")
@login_required
def vendors_detail(vendor_id):
    vendor = getVendorData(vendor_id)
    payment_summary = get_vendor_payment_summary(vendor_id)
    unpaid_total = payment_summary["outstanding"]
    sync_vendor_items_from_order_lines(vendor_id)
    vendor_items = get_vendor_items(vendor_id)
    vendor_bills = get_vendor_bills(vendor_id)
    vendor_orders = get_vendor_order_lines(vendor_id)
    price_report = build_vendor_price_report(
        get_vendor_order_lines(vendor_id, limit=None),
        vendor_items=vendor_items,
    )
    unpaid_items = get_vendor_unpaid_order_lines(vendor_id)
    group_names = get_vendor_stock_groups()
    wallets = [w for w in get_wallet_list() if w["is_active"]]
    return render_template(
        "admin/vendors/detail.html",
        vendor=vendor,
        unpaid_total=unpaid_total,
        vendor_credit_total=payment_summary["credit"],
        payable_after_credit=payment_summary["payable_after_credit"],
        credit_after_open_bills=payment_summary["credit_after_open_bills"],
        vendor_items=vendor_items,
        vendor_bills=vendor_bills,
        vendor_orders=vendor_orders,
        price_report=price_report,
        unpaid_items=unpaid_items,
        group_names=group_names,
        wallets=wallets,
        today=datetime.date.today(),
    )


@admin_bp.get("/vendors/transactions")
@login_required
def vendors_transactions():
    sessions = get_vendor_payment_sessions()
    return render_template(
        "admin/vendors/transactions.html",
        sessions=sessions,
        vendor=None,
    )


@admin_bp.get("/vendors/<int:vendor_id>/transactions")
@login_required
def vendors_transactions_detail(vendor_id):
    vendor = getVendorData(vendor_id)
    if not vendor:
        flash("Vendor tidak ditemukan.")
        return redirect(url_for("admin.vendors_dashboard"))
    sessions = get_vendor_payment_sessions(vendor_id=vendor_id)
    return render_template(
        "admin/vendors/transactions.html",
        sessions=sessions,
        vendor=vendor,
    )


@admin_bp.post("/vendors/transactions/void")
@login_required
def vendors_transactions_void():
    vendor_id_raw = request.form.get("vendor_id")
    payment_date_raw = request.form.get("payment_date")
    wallet_id_raw = request.form.get("wallet_id")
    referer_vendor_id_raw = request.form.get("referer_vendor_id")

    try:
        vendor_id = int(vendor_id_raw)
        payment_date = datetime.date.fromisoformat(payment_date_raw)
        wallet_id = int(wallet_id_raw)
    except (TypeError, ValueError):
        flash("Parameter tidak valid.")
        return redirect(url_for("admin.vendors_transactions"))

    try:
        with db.session.begin_nested():
            void_vendor_bulk_payment_session(
                vendor_id=vendor_id,
                payment_date=payment_date,
                wallet_id=wallet_id,
            )
        db.session.commit()
        flash("Pembayaran berhasil dibatalkan.")
    except ValueError as exc:
        db.session.rollback()
        if str(exc) == "credit_partially_spent":
            flash("Gagal: kredit overpayment sudah sebagian terpakai, tidak bisa dibatalkan.")
        elif str(exc) == "session_not_found":
            flash("Sesi pembayaran tidak ditemukan.")
        else:
            flash("Gagal membatalkan pembayaran.")
    except Exception:
        db.session.rollback()
        flash("Terjadi kesalahan saat membatalkan pembayaran.")

    if referer_vendor_id_raw:
        try:
            return redirect(url_for("admin.vendors_transactions_detail", vendor_id=int(referer_vendor_id_raw)))
        except (TypeError, ValueError):
            pass
    return redirect(url_for("admin.vendors_transactions"))


@admin_bp.post("/vendors/<int:vendor_id>/pay-bulk")
@login_required
def vendors_pay_bulk(vendor_id: int):
    vendor = db.session.get(Vendor, vendor_id)
    if not vendor:
        flash("Vendor tidak ditemukan.")
        return redirect(url_for("admin.vendors_dashboard"))

    payment_date_raw = request.form.get("payment_date")
    wallet_raw = request.form.get("wallet_id")
    payment_amount_raw = request.form.get("payment_amount")
    use_credit = request.form.get("use_vendor_credit") == "on"

    try:
        payment_date = datetime.date.fromisoformat(payment_date_raw)
    except (TypeError, ValueError):
        flash("Tanggal pembayaran tidak valid.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    try:
        wallet_id = int(wallet_raw)
    except (TypeError, ValueError):
        wallet_id = None

    try:
        payment_amount = parse_vendor_payment_amount(payment_amount_raw)
    except ValueError:
        flash("Jumlah pembayaran tidak valid.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    if payment_amount > 0 and (not wallet_id or not isWalletValid(wallet_id)):
        flash("Dompet pembayaran belum dipilih atau tidak aktif.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    if payment_amount > 0 and not hasSufficientBalance(wallet_id, payment_amount):
        flash("Saldo dompet tidak mencukupi untuk pembayaran vendor.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    try:
        with db.session.begin_nested():
            result = settle_vendor_bulk_payment(
                vendor=vendor,
                payment_date=payment_date,
                wallet_id=wallet_id,
                wallet_payment=payment_amount,
                use_credit=use_credit,
                created_by_user_id=getattr(current_user, "user_id", None),
            )
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        if str(exc) == "payment_amount_invalid":
            flash("Jumlah pembayaran tidak valid.")
        elif str(exc) == "wallet_required":
            flash("Dompet pembayaran wajib dipilih jika ada pembayaran baru.")
        elif str(exc) == "no_payment_to_apply":
            flash("Masukkan jumlah pembayaran atau pakai kredit vendor terlebih dulu.")
        else:
            flash("Tidak ada tagihan vendor yang belum lunas.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))
    except Exception:
        db.session.rollback()
        flash("Gagal menyimpan pembayaran bulk.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    created_credit = result.get("created_credit")
    plan = result["plan"]
    remaining_open_amount = plan.remaining_open_amount
    if created_credit:
        flash(
            f"Pembayaran vendor {vendor.name} berhasil. Terpakai {plan.total_applied_to_bills}, sisa tagihan {remaining_open_amount}, kredit baru {created_credit.amount}."
        )
    else:
        flash(
            f"Pembayaran vendor {vendor.name} berhasil. Terpakai {plan.total_applied_to_bills}, sisa tagihan {remaining_open_amount}."
        )
    return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))


@admin_bp.post("/vendors/<int:vendor_id>/clear-unpaid")
@login_required
def vendors_clear_unpaid(vendor_id: int):
    vendor = getVendorData(vendor_id)
    if not vendor:
        flash("Vendor tidak ditemukan.")
        return redirect(url_for("admin.vendors_dashboard"))

    result = delete_vendor_unpaid_orders(vendor_id)
    if result["bill_count"] <= 0:
        flash("Tidak ada tagihan unpaid untuk dihapus.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    flash(
        "Tagihan unpaid dihapus "
        f"({result['bill_count']} bill, {result['line_count']} item)."
    )
    return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))


@admin_bp.post("/vendors/items/<int:vendor_item_id>/stock-group")
@login_required
def vendors_item_stock_group(vendor_item_id: int):
    vendor_id_raw = request.form.get("vendor_id")
    stock_group = (request.form.get("stock_group") or "").strip()
    if not vendor_id_raw:
        flash("Vendor tidak valid.")
        return redirect(url_for("admin.vendors_dashboard"))
    try:
        vendor_id = int(vendor_id_raw)
    except (TypeError, ValueError):
        flash("Vendor tidak valid.")
        return redirect(url_for("admin.vendors_dashboard"))

    stock_group_value = stock_group or None
    if update_vendor_item_group(vendor_item_id, stock_group_value):
        flash("Stock group item diperbarui.")
    else:
        flash("Item vendor tidak ditemukan.")
    return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))


@admin_bp.post("/vendors/<int:vendor_id>/items/stock-group/bulk")
@login_required
def vendors_items_stock_group_bulk(vendor_id: int):
    stock_group = (request.form.get("stock_group") or "").strip()
    match_text = (request.form.get("match_text") or "").strip()

    if not stock_group:
        flash("Stock group wajib diisi.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))
    if not match_text:
        flash("Kata kunci wajib diisi.")
        return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))

    updated = update_vendor_items_group_by_match(
        vendor_id=vendor_id,
        match_text=match_text,
        stock_group=stock_group,
    )
    flash(f"Stock group diperbarui ({updated} item).")
    return redirect(url_for("admin.vendors_detail", vendor_id=vendor_id))
