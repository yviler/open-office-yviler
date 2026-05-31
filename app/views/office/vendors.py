import datetime
from decimal import Decimal, InvalidOperation

from . import office_bp
from flask_login import login_required, current_user
from flask import render_template, request, flash, redirect, url_for

from app import db
from app.models.office.approvals import ApprovalRequest
from app.models.office.vendors import Vendor, Bill, VendorOrderLine
from utils.db.wallet import get_wallet_list, hasSufficientBalance, isWalletValid
from utils.input_parsers import normalize_decimal, normalize_money
from utils.db.vendors import (
    getVendorList,
    addVendor,
    getActiveVendorList,
    getVendorData,
    updateVendorData,
    vendor_outstanding_amount,
    create_vendor_bills,
    sync_vendor_items_from_order_lines,
    get_vendor_items,
    get_vendor_bills,
    get_vendor_order_lines,
    get_vendor_unpaid_order_lines,
    get_vendor_stock_groups,
    update_vendor_item_group,
)
from utils.vendor_orders import recalc_vendor_bill_amount
from utils.vendor_payment_utils import (
    get_vendor_payment_summary,
    parse_vendor_payment_amount,
    settle_vendor_bulk_payment,
)
from utils.vendor_price_report import build_vendor_price_report

_ZERO = Decimal("0")


def _active_wallets():
    return [wallet for wallet in get_wallet_list() if wallet["is_active"]]


def _safe_next_url(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    if raw_url.startswith("/"):
        return raw_url
    return None

@office_bp.get("/vendors")
@login_required
def vendors_dashboard():
    vendors = getVendorList()
    active_vendors = getActiveVendorList()
    unpaid_total = 0
    unpaid_vendors = 0
    for vendor in active_vendors:
        unpaid_total += vendor_outstanding_amount(vendor["vendor_id"])
         
    return render_template(
        "office/vendors/dashboard.html",
        unpaid_total = unpaid_total,
        vendors = vendors,
        total_vendors = len(vendors),
        active_vendors = len(active_vendors),
        )
    
@office_bp.route("/vendors/add", methods=["GET", "POST"])
@login_required
def vendors_new():
    if request.method == "POST":
        name = request.form.get("vendor_name")
        contact_person = request.form.get("vendor_contact")
        phone = int(request.form.get("vendor_phone"))
        is_active = (request.form.get("vendor_status") == 'active')
        category = request.form.get("vendor_category")
        address = request.form.get("vendor_address")
        note = request.form.get("vendor_note")

        vendors = getVendorList()
        for vendor in vendors:
            if name == vendor["name"]:
                flash("Nama vendor sudah ada")
                return redirect(url_for("office.vendors_new"))
        
        addVendor(name, contact_person, phone, address, is_active, note)

        flash(f"Vendor baru atas nama {name} berhasil dimasukkan")

        return redirect(url_for("office.vendors_dashboard"))
    
    return render_template(
        "office/vendors/add_vendor.html"        
    )

@office_bp.route("/vendors/edit/<int:vendor_id>", methods=["GET", "POST"])
@login_required
def vendor_edit(vendor_id):
    vendor = getVendorData(vendor_id)
    if request.method == "POST":
        name = request.form.get("vendor_name")
        contact_person = request.form.get("vendor_contact")
        phone = int(request.form.get("vendor_phone"))
        is_active = (request.form.get("vendor_status") == 'active')
        category = request.form.get("vendor_category")
        address = request.form.get("vendor_address")
        note = request.form.get("vendor_note")
        
        updateVendorData(vendor_id, name, contact_person, phone, address, is_active, note)
        
        flash(f"Vendor {name} berhasil diupdate")
        
        return redirect(url_for("office.vendors_dashboard"))
    return render_template(
        "office/vendors/edit.html",
        vendor = vendor,
    )


@office_bp.get("/vendors/<int:vendor_id>")
@login_required
def vendor_detail(vendor_id):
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
    group_names = get_vendor_stock_groups()
    return render_template(
        "office/vendors/detail.html",
        vendor=vendor,
        unpaid_total=unpaid_total,
        vendor_credit_total=payment_summary["credit"],
        payable_after_credit=payment_summary["payable_after_credit"],
        credit_after_open_bills=payment_summary["credit_after_open_bills"],
        vendor_items=vendor_items,
        vendor_bills=vendor_bills,
        vendor_orders=vendor_orders,
        price_report=price_report,
        group_names=group_names,
    )


@office_bp.post("/vendors/items/<int:vendor_item_id>/stock-group")
@login_required
def vendors_item_stock_group(vendor_item_id: int):
    vendor_id_raw = request.form.get("vendor_id")
    stock_group = (request.form.get("stock_group") or "").strip()
    if not vendor_id_raw:
        flash("Vendor tidak valid.")
        return redirect(url_for("office.vendors_dashboard"))
    try:
        vendor_id = int(vendor_id_raw)
    except (TypeError, ValueError):
        flash("Vendor tidak valid.")
        return redirect(url_for("office.vendors_dashboard"))

    # Only allow selecting from existing groups
    allowed_groups = get_vendor_stock_groups()
    stock_group_value = stock_group if stock_group in allowed_groups else None
    if update_vendor_item_group(vendor_item_id, stock_group_value):
        flash("Stock group item diperbarui.")
    else:
        flash("Item vendor tidak ditemukan.")
    return redirect(url_for("office.vendor_detail", vendor_id=vendor_id))


@office_bp.route("/vendors/orders", methods=["GET", "POST"])
@login_required
def vendors_orders():
    vendors = getActiveVendorList()
    order_date_raw = request.values.get("order_date")
    if order_date_raw:
        try:
            order_date = datetime.date.fromisoformat(order_date_raw)
        except ValueError:
            order_date = datetime.date.today()
            flash("Format tanggal tidak valid.")
    else:
        order_date = datetime.date.today()

    if request.method == "POST":
        order_date_raw = request.form.get("order_date")
        if order_date_raw:
            try:
                order_date = datetime.date.fromisoformat(order_date_raw)
            except ValueError:
                flash("Format tanggal tidak valid.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=request.form.get("session_note") or "",
                )
        else:
            flash("Tanggal order belum dipilih.")
            return render_template(
                "office/vendors/orders.html",
                vendors=vendors,
                order_date=order_date.isoformat(),
                session_note=request.form.get("session_note") or "",
            )

        vendor_ids = request.form.getlist("vendor_id[]")
        item_names = request.form.getlist("item_name[]")
        units = request.form.getlist("unit[]")
        qtys = request.form.getlist("qty[]")
        prices = request.form.getlist("price[]")
        notes = request.form.getlist("note[]")
        session_note = request.form.get("session_note") or ""

        rows = []
        for idx, (vendor_raw, item_name, unit, qty_raw, price_raw, note) in enumerate(
            zip(vendor_ids, item_names, units, qtys, prices, notes), start=1
        ):
            if (
                not vendor_raw
                and not item_name
                and not qty_raw
                and not price_raw
                and not note
            ):
                continue
            if not vendor_raw:
                flash(f"Baris {idx}: vendor wajib dipilih.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )
            if not item_name:
                flash(f"Baris {idx}: nama item wajib diisi.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )
            if not qty_raw or not price_raw:
                flash(f"Baris {idx}: qty dan harga wajib diisi.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )
            try:
                vendor_id = int(vendor_raw)
            except ValueError:
                flash(f"Baris {idx}: vendor tidak valid.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )
            try:
                qty = Decimal(normalize_decimal(qty_raw) or "")
                price = Decimal(normalize_money(price_raw) or "")
            except InvalidOperation:
                flash(f"Baris {idx}: qty/harga harus angka.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )
            if qty <= 0 or price <= 0:
                flash(f"Baris {idx}: qty/harga harus lebih dari 0.")
                return render_template(
                    "office/vendors/orders.html",
                    vendors=vendors,
                    order_date=order_date.isoformat(),
                    session_note=session_note,
                )

            rows.append(
                {
                    "vendor_id": vendor_id,
                    "item_name": item_name.strip(),
                    "unit": unit.strip() if unit else None,
                    "qty": qty,
                    "price": price,
                    "note": (note or "").strip(),
                }
            )

        if not rows:
            flash("Data order kosong.")
            return render_template(
                "office/vendors/orders.html",
                vendors=vendors,
                order_date=order_date.isoformat(),
                session_note=session_note,
            )

        bill_ids = create_vendor_bills(order_date, rows, session_note=session_note)
        flash(f"{len(bill_ids)} bill unpaid berhasil dibuat.")
        return redirect(url_for("office.vendors_unpaid"))
    return render_template(
        "office/vendors/orders.html",
        vendors=vendors,
        order_date=order_date.isoformat(),
        session_note="",
    )


@office_bp.route("/vendors/orders/lines/<int:line_id>/edit", methods=["GET", "POST"])
@login_required
def vendor_order_line_edit(line_id: int):
    next_url = _safe_next_url(request.values.get("next"))
    line = (
        db.session.query(VendorOrderLine)
        .filter(VendorOrderLine.line_id == line_id)
        .first()
    )
    if not line:
        flash("Baris order vendor tidak ditemukan.")
        return redirect(url_for("office.vendors_dashboard"))

    bill = (
        db.session.query(Bill)
        .filter(Bill.bill_id == line.bill_id)
        .first()
    )
    if not bill:
        flash("Tagihan tidak ditemukan.")
        return redirect(url_for("office.vendors_dashboard"))

    if bill.status == "cancelled":
        flash("Tagihan sudah dibatalkan.")
        return redirect(next_url or url_for("office.vendor_detail", vendor_id=line.vendor_id))

    vendor = db.session.get(Vendor, line.vendor_id)

    if request.method == "POST":
        item_name = (request.form.get("item_name") or "").strip()
        unit = (request.form.get("unit") or "").strip()
        qty_raw = (request.form.get("qty") or "").strip()
        price_raw = (request.form.get("price") or "").strip()
        note = (request.form.get("note") or "").strip()
        request_note = (request.form.get("request_note") or "").strip()

        if not item_name:
            flash("Nama item wajib diisi.")
            return render_template(
                "office/vendors/order_line_edit.html",
                line=line,
                bill=bill,
                vendor=vendor,
                next_url=next_url,
                form={
                    "item_name": item_name,
                    "unit": unit,
                    "qty": qty_raw,
                    "price": price_raw,
                    "note": note,
                },
            )

        try:
            qty = Decimal(normalize_decimal(qty_raw) or "")
            price = Decimal(normalize_money(price_raw) or "")
        except (InvalidOperation, TypeError):
            flash("Qty dan harga harus berupa angka.")
            return render_template(
                "office/vendors/order_line_edit.html",
                line=line,
                bill=bill,
                vendor=vendor,
                next_url=next_url,
                form={
                    "item_name": item_name,
                    "unit": unit,
                    "qty": qty_raw,
                    "price": price_raw,
                    "note": note,
                },
            )

        if qty <= _ZERO or price <= _ZERO:
            flash("Qty dan harga harus lebih dari 0.")
            return render_template(
                "office/vendors/order_line_edit.html",
                line=line,
                bill=bill,
                vendor=vendor,
                next_url=next_url,
                form={
                    "item_name": item_name,
                    "unit": unit,
                    "qty": qty_raw,
                    "price": price_raw,
                    "note": note,
                },
            )

        old_data = {
            "item_name": line.item_name,
            "unit": line.unit,
            "qty": str(line.qty),
            "price": str(line.price),
            "note": line.note,
        }
        new_data = {
            "item_name": item_name,
            "unit": unit or None,
            "qty": str(qty),
            "price": str(price),
            "note": note or None,
            "request_note": request_note or None,
        }

        pending_exists = (
            db.session.query(ApprovalRequest)
            .filter(
                ApprovalRequest.entity_type == "vendor_order_line",
                ApprovalRequest.entity_id == line_id,
                ApprovalRequest.status == "pending",
            )
            .first()
        )
        is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
        if pending_exists and not is_privileged:
            flash("Masih ada permintaan perubahan yang menunggu approval.")
            return redirect(next_url or url_for("office.vendor_detail", vendor_id=line.vendor_id))

        try:
            if is_privileged:
                line.item_name = item_name
                line.unit = unit or None
                line.qty = qty
                line.price = price
                line.note = note or None

                recalc_vendor_bill_amount(bill)

                db.session.add(
                    ApprovalRequest(
                        entity_type="vendor_order_line",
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
                db.session.commit()
                flash("Order vendor diperbarui.")
            else:
                db.session.add(
                    ApprovalRequest(
                        entity_type="vendor_order_line",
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

        return redirect(next_url or url_for("office.vendor_detail", vendor_id=line.vendor_id))

    form = {
        "item_name": line.item_name or "",
        "unit": line.unit or "",
        "qty": str(line.qty) if line.qty is not None else "",
        "price": str(line.price) if line.price is not None else "",
        "note": line.note or "",
    }
    return render_template(
        "office/vendors/order_line_edit.html",
        line=line,
        bill=bill,
        vendor=vendor,
        form=form,
        next_url=next_url,
    )


@office_bp.get("/vendors/unpaid")
@login_required
def vendors_unpaid():
    vendors = getActiveVendorList()
    wallets = _active_wallets()
    today = datetime.date.today()
    autoprint = request.args.get("autoprint") == "1"
    unpaid_vendors = []
    unpaid_total = 0
    for vendor in vendors:
        payment_summary = get_vendor_payment_summary(vendor["vendor_id"])
        unpaid = payment_summary["outstanding"]
        unpaid_total += unpaid
        if(unpaid > 0):
            unpaid_vendors.append({
                "vendor_id":vendor["vendor_id"],
                "name":vendor["name"],
                "contact_person":vendor["contact_person"],
                "phone":vendor["phone"],
                "note":vendor["note"],
                "total":unpaid,
                "credit_total": payment_summary["credit"],
                "payable_after_credit": payment_summary["payable_after_credit"],
                "credit_after_open_bills": payment_summary["credit_after_open_bills"],
                "items": get_vendor_unpaid_order_lines(vendor["vendor_id"]),
                })
        
    return render_template(
        "office/vendors/unpaid.html",
        unpaid_total=unpaid_total,
        unpaid_vendors=unpaid_vendors,
        wallets=wallets,
        today=today,
        autoprint=autoprint,
    )


@office_bp.post("/vendors/<int:vendor_id>/pay-bulk")
@login_required
def vendors_pay_bulk(vendor_id: int):
    vendor = db.session.get(Vendor, vendor_id)
    if not vendor:
        flash("Vendor tidak ditemukan.")
        return redirect(url_for("office.vendors_unpaid"))

    payment_date_raw = request.form.get("payment_date")
    wallet_raw = request.form.get("wallet_id")
    payment_amount_raw = request.form.get("payment_amount")
    use_credit = request.form.get("use_vendor_credit") == "on"

    try:
        payment_date = datetime.date.fromisoformat(payment_date_raw)
    except (TypeError, ValueError):
        flash("Tanggal pembayaran tidak valid.")
        return redirect(url_for("office.vendors_unpaid"))

    try:
        wallet_id = int(wallet_raw)
    except (TypeError, ValueError):
        wallet_id = None

    try:
        payment_amount = parse_vendor_payment_amount(payment_amount_raw)
    except ValueError:
        flash("Jumlah pembayaran tidak valid.")
        return redirect(url_for("office.vendors_unpaid"))

    if payment_amount > _ZERO and (not wallet_id or not isWalletValid(wallet_id)):
        flash("Dompet pembayaran belum dipilih atau tidak aktif.")
        return redirect(url_for("office.vendors_unpaid"))

    if payment_amount > _ZERO and not hasSufficientBalance(wallet_id, payment_amount):
        flash("Saldo dompet tidak mencukupi untuk pembayaran vendor.")
        return redirect(url_for("office.vendors_unpaid"))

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
        return redirect(url_for("office.vendors_unpaid"))
    except Exception:
        db.session.rollback()
        flash("Gagal menyimpan pembayaran bulk.")
        return redirect(url_for("office.vendors_unpaid"))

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
    return redirect(url_for("office.vendors_unpaid"))
