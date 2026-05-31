import datetime
import json
from decimal import Decimal, InvalidOperation

from . import office_bp
from flask import redirect, render_template, request, flash, url_for
from flask_login import login_required, current_user

from utils.db.stock import (
    get_stock_summary,
    get_stock_items,
    add_stock_backlog,
    get_stock_backlog_rows,
    get_stock_pos_mappings,
    add_stock_pos_mapping,
    delete_stock_pos_mapping,
    bulk_upsert_stock_pos_mappings,
    delete_stock_backlog,
    get_stock_group_weekday_stats,
    update_stock_pos_mapping_unit,
    upsert_stock_item,
    wizard_save_stock_item,
)
from utils.input_parsers import normalize_decimal

@office_bp.route("/stock/dashboard")
@login_required
def stock_dashboard():
    today = datetime.date.today()
    start_raw = request.args.get("start") or ""
    end_raw = request.args.get("end") or ""

    end_date = today
    if end_raw:
        try:
            end_date = datetime.date.fromisoformat(end_raw)
        except ValueError:
            end_date = today
    start_date = end_date
    if start_raw:
        try:
            start_date = datetime.date.fromisoformat(start_raw)
        except ValueError:
            start_date = end_date

    summary = get_stock_summary(start_date=start_date, end_date=end_date)
    backlog_rows = get_stock_backlog_rows(
        start_date=start_date, end_date=end_date
    )
    stock_items = get_stock_items()
    item_names = sorted({row["name"] for row in summary["rows"]} | {row["name"] for row in stock_items})
    pos_mappings = get_stock_pos_mappings()
    stock_blueprint = request.blueprint or "office"
    is_admin = getattr(current_user, "role", None) in {"admin", "manager"}
    can_adjust = True

    return render_template(
        "office/stock/dashboard.html",
        rows=summary["rows"],
        totals=summary["totals"],
        stock_items=stock_items,
        backlog_rows=backlog_rows,
        pos_mappings=pos_mappings,
        item_names=item_names,
        start_value=start_date.isoformat() if start_date else "",
        end_value=end_date.isoformat() if end_date else "",
        stock_blueprint=stock_blueprint,
        is_admin=is_admin,
        can_adjust=can_adjust,
    )


@office_bp.route("/stock/group/<path:group_name>")
@login_required
def stock_group_analytics(group_name: str):
    stock_blueprint = request.blueprint or "office"
    stats = get_stock_group_weekday_stats(group_name)
    return render_template(
        "office/stock/group_analytics.html",
        group_name=stats["group_name"],
        totals=stats["totals"],
        weekday_rows=stats["weekday_rows"],
        unit_label=stats["unit_label"],
        pos_unit_label=stats["pos_unit_label"],
        is_weight=stats["is_weight"],
        stock_blueprint=stock_blueprint,
    )

@office_bp.route("/stock/backlog", methods=["POST"])
@login_required
def stock_backlog():
    stock_blueprint = request.blueprint or "office"
    item_name = (request.form.get("item_name") or "").strip()
    date_raw = (request.form.get("backlog_date") or "").strip()
    qty_raw = (request.form.get("qty_kg") or "").strip()
    kind_raw = (request.form.get("kind") or "backlog").strip().lower()
    note = (request.form.get("note") or "").strip()

    if kind_raw not in {"backlog", "outflow"}:
        flash("Jenis penyesuaian tidak valid.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if not item_name or not qty_raw:
        flash("Group dan qty wajib diisi.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if kind_raw == "outflow" and not note:
        flash("Alasan wajib diisi untuk pengurangan stock.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if date_raw:
        try:
            backlog_date = datetime.date.fromisoformat(date_raw)
        except ValueError:
            flash("Tanggal backlog tidak valid.")
            return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))
    else:
        backlog_date = datetime.date.today()

    try:
        qty_value = Decimal(normalize_decimal(qty_raw) or "")
    except (InvalidOperation, TypeError):
        flash("Qty backlog tidak valid.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))
    if qty_value <= 0:
        flash("Qty harus lebih dari 0.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    try:
        add_stock_backlog(
            item_name=item_name,
            backlog_date=backlog_date,
            qty_kg=qty_value,
            kind=kind_raw,
            note=note or None,
            created_by_user_id=getattr(current_user, "user_id", None),
        )
    except Exception:
        flash("Gagal menyimpan backlog.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    flash("Backlog stock disimpan.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/item", methods=["POST"])
@login_required
def stock_item_save():
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    name = (request.form.get("name") or "").strip()
    unit = (request.form.get("unit") or "").strip()
    menu_item_name = (request.form.get("menu_item_name") or "").strip()
    menu_unit = (request.form.get("menu_unit") or "").strip()
    estimated_grams_raw = (request.form.get("estimated_grams_per_menu_unit") or "").strip()
    note = (request.form.get("note") or "").strip()

    if not name or not unit:
        flash("Nama item stock dan unit wajib diisi.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    estimated_grams_value = None
    if estimated_grams_raw:
        try:
            estimated_grams_value = Decimal(normalize_decimal(estimated_grams_raw) or "")
        except (InvalidOperation, TypeError):
            flash("Estimasi gram per porsi tidak valid.")
            return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))
        if estimated_grams_value <= 0:
            flash("Estimasi gram per porsi harus lebih dari 0.")
            return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if not menu_item_name:
        menu_unit = ""

    if unit.strip().lower() in {"kg", "kilogram", "kilo", "g", "gram", "grams", "ons", "on", "lb", "lbs", "pound", "pounds"}:
        menu_unit_norm = menu_unit.strip().lower()
        if menu_item_name and menu_unit_norm and menu_unit_norm not in {"kg", "kilogram", "kilo", "g", "gram", "grams", "ons", "on", "lb", "lbs", "pound", "pounds"} and estimated_grams_value is None:
            flash("Item stock berbasis berat yang dijual per porsi wajib isi estimasi gram per porsi.")
            return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))
    else:
        estimated_grams_value = None

    try:
        upsert_stock_item(
            name=name,
            unit=unit,
            menu_item_name=menu_item_name or None,
            menu_unit=menu_unit or None,
            estimated_grams_per_menu_unit=estimated_grams_value,
            note=note or None,
            created_by_user_id=getattr(current_user, "user_id", None),
        )
    except Exception:
        flash("Gagal menyimpan item stock.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    flash("Item stock disimpan.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/mapping", methods=["POST"])
@login_required
def stock_pos_mapping_add():
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    pos_item_name = (request.form.get("pos_item_name") or "").strip()
    stock_group = (request.form.get("stock_group") or "").strip()
    unit = (request.form.get("unit") or "").strip()
    note = (request.form.get("note") or "").strip()

    if not pos_item_name or not stock_group:
        flash("Nama POS dan group wajib diisi.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    try:
        add_stock_pos_mapping(
            pos_item_name=pos_item_name,
            stock_group=stock_group,
            unit=unit or None,
            note=note or None,
            created_by_user_id=getattr(current_user, "user_id", None),
        )
    except Exception:
        flash("Gagal menyimpan mapping POS.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    flash("Mapping POS disimpan.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/mapping/bulk", methods=["POST"])
@login_required
def stock_pos_mapping_bulk():
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    match_text = (request.form.get("match_text") or "").strip()
    match_mode = (request.form.get("match_mode") or "contains").strip().lower()
    stock_group = (request.form.get("stock_group") or "").strip()
    unit = (request.form.get("unit") or "").strip()
    note = (request.form.get("note") or "").strip()

    if not match_text or not stock_group:
        flash("Kata kunci dan group wajib diisi.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    try:
        affected = bulk_upsert_stock_pos_mappings(
            match_text=match_text,
            match_mode=match_mode,
            stock_group=stock_group,
            unit=unit or None,
            note=note or None,
            created_by_user_id=getattr(current_user, "user_id", None),
        )
    except Exception:
        flash("Gagal menyimpan mapping POS.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    flash(f"Mapping POS disimpan untuk {affected} item.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/mapping/<int:mapping_id>/delete", methods=["POST"])
@login_required
def stock_pos_mapping_delete(mapping_id: int):
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if delete_stock_pos_mapping(mapping_id):
        flash("Mapping POS dihapus.")
    else:
        flash("Mapping POS tidak ditemukan.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/mapping/<int:mapping_id>/unit", methods=["POST"])
@login_required
def stock_pos_mapping_unit_update(mapping_id: int):
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    unit = (request.form.get("unit") or "").strip()
    unit_value = unit or None

    try:
        if update_stock_pos_mapping_unit(mapping_id, unit_value):
            flash("Unit mapping POS disimpan.")
        else:
            flash("Mapping POS tidak ditemukan.")
    except Exception:
        flash("Gagal menyimpan unit mapping POS.")

    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/backlog/<int:backlog_id>/delete", methods=["POST"])
@login_required
def stock_backlog_delete(backlog_id: int):
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    if delete_stock_backlog(backlog_id):
        flash("Backlog dihapus.")
    else:
        flash("Backlog tidak ditemukan.")
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))


@office_bp.route("/stock/item/wizard", methods=["POST"])
@login_required
def stock_item_wizard():
    stock_blueprint = request.blueprint or "office"
    if getattr(current_user, "role", None) not in {"admin", "manager"}:
        flash("Akses ditolak.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    name = (request.form.get("name") or "").strip()
    unit = (request.form.get("unit") or "").strip()
    note = (request.form.get("note") or "").strip()
    mappings_raw = (request.form.get("mappings_json") or "").strip()
    stock_item_id_raw = (request.form.get("stock_item_id") or "").strip()

    if not name or not unit:
        flash("Nama item stock dan unit wajib diisi.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    stock_item_id_val = None
    if stock_item_id_raw:
        try:
            stock_item_id_val = int(stock_item_id_raw)
        except ValueError:
            pass

    mappings = []
    if mappings_raw:
        try:
            parsed = json.loads(mappings_raw)
            if isinstance(parsed, list):
                mappings = parsed
        except (ValueError, TypeError):
            flash("Format mapping POS tidak valid.")
            return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    try:
        wizard_save_stock_item(
            name=name,
            unit=unit,
            note=note or None,
            mappings=mappings,
            created_by_user_id=getattr(current_user, "user_id", None),
            stock_item_id=stock_item_id_val,
        )
    except Exception:
        flash("Gagal menyimpan item stock.")
        return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))

    mapped_count = len([m for m in mappings if (m.get("pos_item_name") or "").strip()])
    flash(f"Item stock '{name}' disimpan" + (f" dengan {mapped_count} mapping POS." if mapped_count else "."))
    return redirect(url_for(f"{stock_blueprint}.stock_dashboard"))
