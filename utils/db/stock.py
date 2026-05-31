from __future__ import annotations

import datetime
from decimal import Decimal

from psycopg.rows import dict_row

from .auth import _conn

_ZERO = Decimal("0")
_WEIGHT_UNITS = {
    "kg",
    "kilogram",
    "kilo",
    "g",
    "gram",
    "grams",
    "ons",
    "on",
    "lb",
    "lbs",
    "pound",
    "pounds",
}


def _normalize_name(name: str | None) -> str:
    return (name or "").strip().lower()


def _normalize_unit(unit: str | None) -> str:
    return (unit or "").strip().lower()


def _is_weight_unit(unit: str | None) -> bool:
    return _normalize_unit(unit) in _WEIGHT_UNITS


def _to_decimal(value) -> Decimal:
    if value is None:
        return _ZERO
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _to_kg(qty, unit: str | None) -> Decimal:
    qty_value = _to_decimal(qty)
    unit_value = _normalize_unit(unit)
    if not unit_value:
        return qty_value
    if unit_value in {"kg", "kilogram", "kilo"}:
        return qty_value
    if unit_value in {"g", "gram", "grams"}:
        return qty_value / Decimal("1000")
    if unit_value in {"ons", "on"}:
        return qty_value / Decimal("10")
    if unit_value in {"lb", "lbs", "pound", "pounds"}:
        return qty_value * Decimal("0.453592")
    return qty_value


def _apply_date_filter(base_query: str, column: str, start_date, end_date, params: list) -> str:
    clauses = []
    if start_date:
        clauses.append(f"{column} >= %s")
        params.append(start_date)
    if end_date:
        clauses.append(f"{column} <= %s")
        params.append(end_date)
    if clauses:
        base_query += " AND " + " AND ".join(clauses)
    return base_query


def _estimate_weight_usage_from_pos_qty(
    qty,
    *,
    pos_unit: str | None,
    estimated_grams_per_menu_unit: Decimal | None,
) -> Decimal:
    qty_value = _to_decimal(qty)
    if estimated_grams_per_menu_unit and estimated_grams_per_menu_unit > _ZERO:
        return (qty_value * estimated_grams_per_menu_unit) / Decimal("1000")
    unit_value = _normalize_unit(pos_unit)
    if unit_value and _is_weight_unit(unit_value):
        return _to_kg(qty_value, pos_unit)
    # Backward-compatible fallback: historical stock groups assume POS qty is ons.
    return qty_value / Decimal("10")


def _estimate_portions_from_stock_qty(
    stock_qty,
    *,
    estimated_grams_per_menu_unit: Decimal | None,
) -> Decimal | None:
    if not estimated_grams_per_menu_unit or estimated_grams_per_menu_unit <= _ZERO:
        return None
    return (_to_decimal(stock_qty) * Decimal("1000")) / estimated_grams_per_menu_unit


def _load_stock_group_metadata() -> dict:
    vendor_item_groups: dict[int, dict[str, str]] = {}
    group_display: dict[str, str] = {}
    group_units: dict[str, str] = {}
    group_is_weight: dict[str, bool] = {}
    group_pos_units: dict[str, str] = {}
    group_portion_estimates: dict[str, Decimal] = {}
    menu_item_groups: dict[str, str] = {}
    alias_item_groups: dict[str, str] = {}
    pos_item_grams: dict[str, Decimal] = {}

    def register_stock_unit(group_key: str, unit: str | None):
        unit_value = _normalize_unit(unit)
        if not unit_value:
            return
        if _is_weight_unit(unit_value):
            group_is_weight[group_key] = True
            group_units.setdefault(group_key, "kg")
            return
        if group_is_weight.get(group_key) is True:
            return
        group_units.setdefault(group_key, unit.strip())
        group_is_weight.setdefault(group_key, False)

    def register_pos_unit(group_key: str, unit: str | None):
        unit_value = (unit or "").strip()
        if unit_value and group_key not in group_pos_units:
            group_pos_units[group_key] = unit_value

    try:
        with _conn() as conn:
            with conn.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    """
                    SELECT
                        name,
                        unit,
                        menu_item_name,
                        menu_unit,
                        estimated_grams_per_menu_unit
                    FROM office.stock_items
                    WHERE is_active = TRUE
                    ORDER BY name
                    """
                )
                for row in cursor.fetchall():
                    name = row["name"]
                    if not name:
                        continue
                    group_key = _normalize_name(name)
                    group_display.setdefault(group_key, name)
                    register_stock_unit(group_key, row["unit"])
                    register_pos_unit(group_key, row["menu_unit"])
                    if row["menu_item_name"]:
                        menu_item_groups[_normalize_name(row["menu_item_name"])] = group_key
                    if row["estimated_grams_per_menu_unit"] is not None:
                        estimate_value = _to_decimal(row["estimated_grams_per_menu_unit"])
                        if estimate_value > _ZERO:
                            group_portion_estimates[group_key] = estimate_value
    except Exception:
        pass

    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    vi.vendor_id,
                    COALESCE(i.name, vi.item_name) AS name,
                    vi.stock_group,
                    COALESCE(i.unit_default, '') AS unit_default
                FROM office.vendor_items vi
                LEFT JOIN office.items i
                    ON i.item_id = vi.item_id
                WHERE vi.is_active = TRUE
                  AND vi.stock_group IS NOT NULL
                  AND vi.stock_group <> ''
                """
            )
            for row in cursor.fetchall():
                name = row["name"]
                stock_group = row["stock_group"]
                if not name or not stock_group:
                    continue
                item_key = _normalize_name(name)
                group_key = _normalize_name(stock_group)
                vendor_item_groups.setdefault(row["vendor_id"], {})[item_key] = group_key
                group_display.setdefault(group_key, stock_group)
                register_stock_unit(group_key, row["unit_default"])

            cursor.execute(
                """
                SELECT pos_item_name, stock_group, unit, estimated_grams_per_menu_unit
                FROM office.stock_pos_mappings
                WHERE stock_group IS NOT NULL AND stock_group <> ''
                """
            )
            for row in cursor.fetchall():
                group_name = row["stock_group"]
                pos_item_name = row["pos_item_name"]
                if not group_name:
                    continue
                group_key = _normalize_name(group_name)
                group_display.setdefault(group_key, group_name)
                register_pos_unit(group_key, row["unit"])
                register_stock_unit(group_key, row["unit"])
                if pos_item_name:
                    item_key = _normalize_name(pos_item_name)
                    alias_item_groups[item_key] = group_key
                    grams_val = row.get("estimated_grams_per_menu_unit")
                    if grams_val is not None:
                        g = _to_decimal(grams_val)
                        if g > _ZERO:
                            pos_item_grams[item_key] = g
                            # Populate group-level estimate so estimated_portions is computable
                            group_portion_estimates.setdefault(group_key, g)
                            # If no explicit pos unit is set, items with gram/porsi are sold per porsi
                            if group_key not in group_pos_units and not row.get("unit"):
                                group_pos_units[group_key] = "porsi"

    return {
        "vendor_item_groups": vendor_item_groups,
        "group_display": group_display,
        "group_units": group_units,
        "group_is_weight": group_is_weight,
        "group_pos_units": group_pos_units,
        "group_portion_estimates": group_portion_estimates,
        "menu_item_groups": menu_item_groups,
        "alias_item_groups": alias_item_groups,
        "pos_item_grams": pos_item_grams,
    }


def get_stock_items() -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            try:
                cursor.execute(
                    """
                    SELECT
                        stock_item_id,
                        name,
                        unit,
                        menu_item_name,
                        menu_unit,
                        estimated_grams_per_menu_unit,
                        note,
                        is_active,
                        created_at
                    FROM office.stock_items
                    ORDER BY name
                    """
                )
            except Exception:
                return []
            return cursor.fetchall()


def upsert_stock_item(
    *,
    name: str,
    unit: str,
    menu_item_name: str | None,
    menu_unit: str | None,
    estimated_grams_per_menu_unit,
    note: str | None,
    created_by_user_id: int | None,
    stock_item_id: int | None = None,
) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            if stock_item_id is not None:
                cursor.execute(
                    """
                    UPDATE office.stock_items
                    SET name = %s,
                        unit = %s,
                        menu_item_name = %s,
                        menu_unit = %s,
                        estimated_grams_per_menu_unit = %s,
                        note = %s,
                        is_active = TRUE
                    WHERE stock_item_id = %s
                    """,
                    (
                        name,
                        unit,
                        menu_item_name,
                        menu_unit,
                        estimated_grams_per_menu_unit,
                        note,
                        stock_item_id,
                    ),
                )
                conn.commit()
                return stock_item_id
            cursor.execute(
                """
                SELECT stock_item_id
                FROM office.stock_items
                WHERE lower(name) = lower(%s)
                """,
                (name,),
            )
            row = cursor.fetchone()
            if row:
                stock_item_id = row[0]
                cursor.execute(
                    """
                    UPDATE office.stock_items
                    SET name = %s,
                        unit = %s,
                        menu_item_name = %s,
                        menu_unit = %s,
                        estimated_grams_per_menu_unit = %s,
                        note = %s,
                        is_active = TRUE
                    WHERE stock_item_id = %s
                    """,
                    (
                        name,
                        unit,
                        menu_item_name,
                        menu_unit,
                        estimated_grams_per_menu_unit,
                        note,
                        stock_item_id,
                    ),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO office.stock_items
                        (
                            name,
                            unit,
                            menu_item_name,
                            menu_unit,
                            estimated_grams_per_menu_unit,
                            note,
                            created_by_user_id
                        )
                    VALUES
                        (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING stock_item_id
                    """,
                    (
                        name,
                        unit,
                        menu_item_name,
                        menu_unit,
                        estimated_grams_per_menu_unit,
                        note,
                        created_by_user_id,
                    ),
                )
                stock_item_id = cursor.fetchone()[0]
        conn.commit()
    return stock_item_id


def wizard_save_stock_item(
    *,
    name: str,
    unit: str,
    note: str | None,
    mappings: list[dict],
    created_by_user_id: int | None,
    stock_item_id: int | None = None,
) -> int:
    """Create/update a stock item and upsert all POS mappings atomically."""
    stock_item_id = upsert_stock_item(
        name=name,
        unit=unit,
        menu_item_name=None,
        menu_unit=None,
        estimated_grams_per_menu_unit=None,
        note=note,
        created_by_user_id=created_by_user_id,
        stock_item_id=stock_item_id,
    )
    for mapping in mappings:
        pos_item_name = (mapping.get("pos_item_name") or "").strip()
        if not pos_item_name:
            continue
        grams_raw = mapping.get("grams")
        grams_value = None
        if grams_raw:
            try:
                g = Decimal(str(grams_raw))
                if g > _ZERO:
                    grams_value = g
            except Exception:
                pass
        add_stock_pos_mapping(
            pos_item_name=pos_item_name,
            stock_group=name,
            unit=None,
            estimated_grams_per_menu_unit=grams_value,
            note=None,
            created_by_user_id=created_by_user_id,
        )
    return stock_item_id


def get_stock_summary(start_date=None, end_date=None) -> dict:
    metadata = _load_stock_group_metadata()
    vendor_item_groups = metadata["vendor_item_groups"]
    group_display = metadata["group_display"]
    group_units = metadata["group_units"]
    group_is_weight = metadata["group_is_weight"]
    group_pos_units = metadata["group_pos_units"]
    group_portion_estimates = metadata["group_portion_estimates"]
    menu_item_groups = metadata["menu_item_groups"]
    alias_item_groups = metadata["alias_item_groups"]

    pos_item_grams = metadata["pos_item_grams"]

    def _sum_shipments(*, start=None, end=None, before=None, capture_units: bool = False) -> dict:
        totals: dict[str, Decimal] = {}
        with _conn() as conn:
            with conn.cursor(row_factory=dict_row) as cursor:
                params: list = []
                query = """
                    SELECT vendor_id, item_name, unit, qty
                    FROM office.vendor_order_lines
                    WHERE item_name IS NOT NULL AND item_name <> ''
                """
                if before:
                    query += " AND order_date < %s"
                    params.append(before)
                else:
                    query = _apply_date_filter(query, "order_date", start, end, params)
                cursor.execute(query, params)
                for row in cursor.fetchall():
                    name = row["item_name"]
                    vendor_id = row["vendor_id"]
                    item_key = _normalize_name(name)
                    group_key = vendor_item_groups.get(vendor_id, {}).get(item_key)
                    if not group_key:
                        continue
                    if capture_units:
                        unit_value = row["unit"]
                        if _is_weight_unit(unit_value):
                            group_is_weight[group_key] = True
                            group_units.setdefault(group_key, "kg")
                        elif group_is_weight.get(group_key) is not True and unit_value:
                            group_units.setdefault(group_key, unit_value.strip())
                            group_is_weight.setdefault(group_key, False)
                    qty_kg = _to_kg(row["qty"], row["unit"])
                    totals[group_key] = totals.get(group_key, _ZERO) + qty_kg
        return totals

    def _sum_pos(*, start=None, end=None, before=None) -> tuple[dict, dict, dict]:
        # Returns (qty_total, kg_from_item_grams, qty_no_grams)
        qty_total: dict[str, Decimal] = {}
        kg_from_grams: dict[str, Decimal] = {}
        qty_no_grams: dict[str, Decimal] = {}
        with _conn() as conn:
            with conn.cursor(row_factory=dict_row) as cursor:
                params: list = []
                query = """
                    SELECT
                        oi.item_name,
                        SUM(GREATEST(COALESCE(oi.qty, 0) - COALESCE(oi.void_qty, 0), 0))::numeric AS qty
                    FROM public.order_items oi
                    WHERE oi.status IN ('paid', 'printed')
                      AND oi.item_name IS NOT NULL
                      AND oi.item_name <> ''
                """
                if before:
                    query += " AND oi.timestamp::date < %s"
                    params.append(before)
                else:
                    query = _apply_date_filter(query, "oi.timestamp::date", start, end, params)
                query += " GROUP BY oi.item_name"
                cursor.execute(query, params)
                for row in cursor.fetchall():
                    item_key = _normalize_name(row["item_name"])
                    group_key = menu_item_groups.get(item_key) or alias_item_groups.get(item_key)
                    if not group_key:
                        continue
                    qty = _to_decimal(row["qty"])
                    qty_total[group_key] = qty_total.get(group_key, _ZERO) + qty
                    item_grams = pos_item_grams.get(item_key)
                    if item_grams and item_grams > _ZERO:
                        kg = qty * item_grams / Decimal("1000")
                        kg_from_grams[group_key] = kg_from_grams.get(group_key, _ZERO) + kg
                    else:
                        qty_no_grams[group_key] = qty_no_grams.get(group_key, _ZERO) + qty
        return qty_total, kg_from_grams, qty_no_grams

    def _sum_backlogs(
        *, start=None, end=None, before=None
    ) -> tuple[dict, Decimal, Decimal, dict, dict]:
        totals: dict[str, Decimal] = {}
        totals_in: dict[str, Decimal] = {}
        totals_out: dict[str, Decimal] = {}
        total_in = _ZERO
        total_out = _ZERO
        with _conn() as conn:
            with conn.cursor(row_factory=dict_row) as cursor:
                params: list = []
                query = """
                    SELECT item_name, kind, SUM(qty_kg)::numeric AS qty_kg
                    FROM office.stock_backlogs
                    WHERE item_name IS NOT NULL AND item_name <> ''
                """
                if before:
                    query += " AND backlog_date < %s"
                    params.append(before)
                else:
                    query = _apply_date_filter(query, "backlog_date", start, end, params)
                query += " GROUP BY item_name, kind"
                cursor.execute(query, params)
                for row in cursor.fetchall():
                    name = row["item_name"]
                    key = _normalize_name(name)
                    kind = (row["kind"] or "backlog").strip().lower()
                    qty_value = _to_decimal(row["qty_kg"])
                    if kind == "outflow":
                        totals[key] = totals.get(key, _ZERO) - qty_value
                        totals_out[key] = totals_out.get(key, _ZERO) + qty_value
                        total_out += qty_value
                    else:
                        totals[key] = totals.get(key, _ZERO) + qty_value
                        totals_in[key] = totals_in.get(key, _ZERO) + qty_value
                        total_in += qty_value
        return totals, total_in, total_out, totals_in, totals_out

    shipments_all = _sum_shipments(capture_units=True)
    shipments_range = _sum_shipments(start=start_date, end=end_date)
    shipments_before = _sum_shipments(before=start_date) if start_date else {}

    pos_range_qty, pos_range_kg_p, pos_range_qty_fb = _sum_pos(start=start_date, end=end_date)
    pos_all_qty, pos_all_kg_p, pos_all_qty_fb = _sum_pos()

    (
        backlog_range,
        _backlog_in_range,
        _outflow_range,
        backlog_in_by_group,
        outflow_by_group,
    ) = _sum_backlogs(start=start_date, end=end_date)
    if start_date:
        backlog_before, _, _, _, _ = _sum_backlogs(before=start_date)
    else:
        backlog_before = {}
    (
        backlog_all,
        _backlog_in_all,
        _outflow_all,
        backlog_in_all_by_group,
        outflow_all_by_group,
    ) = _sum_backlogs()

    keys = (
        set(group_display.keys())
        | set(shipments_range.keys())
        | set(shipments_before.keys())
        | set(shipments_all.keys())
        | set(backlog_range.keys())
        | set(backlog_before.keys())
        | set(backlog_all.keys())
        | set(pos_range_qty.keys())
        | set(pos_all_qty.keys())
    )

    rows = []
    total_shipments_range = _ZERO
    total_backlog_range = _ZERO
    total_pos_range_kg = _ZERO
    total_stock_all = _ZERO
    total_backlog_in_range = _ZERO
    total_outflow_range = _ZERO
    total_backlog_in_all = _ZERO
    total_outflow_all = _ZERO
    any_non_weight = False

    for key in sorted(keys, key=lambda k: (group_display.get(k) or k)):
        name = group_display.get(key) or key
        is_weight = group_is_weight.get(key)
        if is_weight is None:
            is_weight = key in shipments_all
        unit = "kg" if is_weight else (group_units.get(key) or "unit")
        pos_unit = group_pos_units.get(key) or ("ons" if is_weight else unit)
        estimated_grams = group_portion_estimates.get(key)
        shipped_range = shipments_range.get(key, _ZERO)
        shipped_before = shipments_before.get(key, _ZERO)
        backlog_range_kg = backlog_range.get(key, _ZERO)
        backlog_before_kg = backlog_before.get(key, _ZERO)
        pos_range_qty_val = pos_range_qty.get(key, _ZERO)
        pos_range_kg = None
        if is_weight:
            pos_range_kg = pos_range_kg_p.get(key, _ZERO) + _estimate_weight_usage_from_pos_qty(
                pos_range_qty_fb.get(key, _ZERO),
                pos_unit=pos_unit,
                estimated_grams_per_menu_unit=estimated_grams,
            )
        pos_all_qty_val = pos_all_qty.get(key, _ZERO)
        pos_all_kg = None
        if is_weight:
            pos_all_kg = pos_all_kg_p.get(key, _ZERO) + _estimate_weight_usage_from_pos_qty(
                pos_all_qty_fb.get(key, _ZERO),
                pos_unit=pos_unit,
                estimated_grams_per_menu_unit=estimated_grams,
            )
        stock_all_kg = (
            shipments_all.get(key, _ZERO)
            + backlog_all.get(key, _ZERO)
            - (pos_all_kg if is_weight else pos_all_qty_val)
        )
        estimated_portions = (
            _estimate_portions_from_stock_qty(
                stock_all_kg,
                estimated_grams_per_menu_unit=estimated_grams,
            )
            if is_weight
            else None
        )

        if is_weight:
            total_shipments_range += shipped_range
            total_backlog_range += backlog_range_kg
            total_pos_range_kg += pos_range_kg or _ZERO
            total_stock_all += stock_all_kg
            total_backlog_in_range += backlog_in_by_group.get(key, _ZERO)
            total_outflow_range += outflow_by_group.get(key, _ZERO)
            total_backlog_in_all += backlog_in_all_by_group.get(key, _ZERO)
            total_outflow_all += outflow_all_by_group.get(key, _ZERO)
        else:
            any_non_weight = True

        rows.append(
            {
                "name": name,
                "unit": unit,
                "is_weight": is_weight,
                "shipments_before_kg": shipped_before,
                "shipments_kg": shipped_range,
                "backlog_before_kg": backlog_before_kg,
                "backlog_kg": backlog_range_kg,
                "pos_qty": pos_range_qty_val,
                "pos_unit": pos_unit,
                "pos_kg": pos_range_kg,
                "stock_kg": stock_all_kg,
                "estimated_portions": estimated_portions,
            }
        )

    return {
        "rows": rows,
        "totals": {
            "shipments_kg": total_shipments_range,
            "backlog_kg": total_backlog_range,
            "backlog_in_kg": total_backlog_in_range,
            "outflow_kg": total_outflow_range,
            "pos_kg": total_pos_range_kg,
            "stock_kg": total_stock_all,
            "backlog_in_all_kg": total_backlog_in_all,
            "outflow_all_kg": total_outflow_all,
            "has_non_weight": any_non_weight,
        },
    }


def get_stock_group_weekday_stats(group_name: str) -> dict:
    group_key = _normalize_name(group_name)
    if not group_key:
        return {
            "group_name": group_name,
            "weekday_rows": [],
            "totals": {
                "shipments_kg": _ZERO,
                "backlog_kg": _ZERO,
                "pos_qty": _ZERO,
                "pos_kg": _ZERO,
                "stock_kg": _ZERO,
                "days": 0,
            },
            "unit_label": "kg",
            "pos_unit_label": "ons",
            "is_weight": True,
        }

    metadata = _load_stock_group_metadata()
    vendor_item_groups = metadata["vendor_item_groups"]
    group_display = metadata["group_display"]
    group_units = metadata["group_units"]
    group_is_weight = metadata["group_is_weight"]
    group_pos_units = metadata["group_pos_units"]
    group_portion_estimates = metadata["group_portion_estimates"]
    menu_item_groups = metadata["menu_item_groups"]
    alias_item_groups = metadata["alias_item_groups"]

    shipments_by_date: dict[datetime.date, Decimal] = {}
    unit_label = group_units.get(group_key)
    is_weight = group_is_weight.get(group_key)
    pos_unit_label = group_pos_units.get(group_key)
    estimated_grams = group_portion_estimates.get(group_key)
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT vol.order_date AS day, vol.vendor_id, vol.item_name, vol.qty, vol.unit
                FROM office.vendor_order_lines vol
                """,
            )
            for row in cursor.fetchall():
                item_key = _normalize_name(row["item_name"])
                row_group_key = vendor_item_groups.get(row["vendor_id"], {}).get(item_key)
                if row_group_key != group_key:
                    continue
                day = row["day"]
                unit_value = row["unit"]
                unit_norm = _normalize_unit(unit_value)
                if unit_norm:
                    if _is_weight_unit(unit_norm):
                        is_weight = True
                        unit_label = "kg"
                    elif is_weight is None:
                        is_weight = False
                        unit_label = unit_value.strip()
                shipments_by_date[day] = shipments_by_date.get(day, _ZERO) + _to_kg(
                    row["qty"], row["unit"]
                )

    pos_by_date: dict[datetime.date, Decimal] = {}
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    oi.timestamp::date AS day,
                    oi.item_name,
                    SUM(GREATEST(COALESCE(oi.qty, 0) - COALESCE(oi.void_qty, 0), 0))::numeric AS qty
                FROM public.order_items oi
                WHERE oi.status IN ('paid', 'printed')
                  AND oi.item_name IS NOT NULL
                  AND oi.item_name <> ''
                GROUP BY oi.timestamp::date, oi.item_name
                """,
            )
            for row in cursor.fetchall():
                item_key = _normalize_name(row["item_name"])
                row_group_key = menu_item_groups.get(item_key) or alias_item_groups.get(item_key)
                if row_group_key != group_key:
                    continue
                day = row["day"]
                pos_by_date[day] = pos_by_date.get(day, _ZERO) + _to_decimal(row["qty"])

    backlog_total = _ZERO
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT kind, SUM(qty_kg)::numeric AS qty_kg
                FROM office.stock_backlogs
                WHERE lower(item_name) = %s
                GROUP BY kind
                """,
                (group_key,),
            )
            for row in cursor.fetchall():
                qty = _to_decimal(row["qty_kg"])
                kind = (row["kind"] or "backlog").strip().lower()
                if kind == "outflow":
                    backlog_total -= qty
                else:
                    backlog_total += qty

    weekday_labels = [
        "Senin",
        "Selasa",
        "Rabu",
        "Kamis",
        "Jumat",
        "Sabtu",
        "Minggu",
    ]
    weekday_totals = {
        idx: {
            "shipments_kg": _ZERO,
            "pos_qty": _ZERO,
            "pos_kg": _ZERO,
            "count": 0,
            "max_pos_qty": None,
            "min_pos_qty": None,
        }
        for idx in range(7)
    }
    if is_weight is None:
        is_weight = bool(shipments_by_date)

    dates = sorted(set(shipments_by_date) | set(pos_by_date))
    for day in dates:
        shipments_kg = shipments_by_date.get(day, _ZERO)
        pos_qty = pos_by_date.get(day, _ZERO)
        if shipments_kg == _ZERO and pos_qty == _ZERO:
            continue
        pos_kg = (
            _estimate_weight_usage_from_pos_qty(
                pos_qty,
                pos_unit=pos_unit_label or "ons",
                estimated_grams_per_menu_unit=estimated_grams,
            )
            if is_weight
            else _ZERO
        )
        weekday = day.weekday()
        weekday_totals[weekday]["shipments_kg"] += shipments_kg
        weekday_totals[weekday]["pos_qty"] += pos_qty
        weekday_totals[weekday]["pos_kg"] += pos_kg
        weekday_totals[weekday]["count"] += 1
        if pos_qty > _ZERO:
            current_max = weekday_totals[weekday]["max_pos_qty"]
            current_min = weekday_totals[weekday]["min_pos_qty"]
            if current_max is None or pos_qty > current_max:
                weekday_totals[weekday]["max_pos_qty"] = pos_qty
            if current_min is None or pos_qty < current_min:
                weekday_totals[weekday]["min_pos_qty"] = pos_qty

    weekday_rows = []
    total_shipments = _ZERO
    total_pos_qty = _ZERO
    total_pos_kg = _ZERO
    total_days = 0
    unit_label = "kg" if is_weight else (unit_label or "unit")
    pos_unit_label = pos_unit_label or ("ons" if is_weight else unit_label)
    for idx, label in enumerate(weekday_labels):
        count = weekday_totals[idx]["count"]
        if count:
            avg_shipments = weekday_totals[idx]["shipments_kg"] / count
            avg_pos_qty = weekday_totals[idx]["pos_qty"] / count
            avg_pos_kg = weekday_totals[idx]["pos_kg"] / count if is_weight else _ZERO
        else:
            avg_shipments = _ZERO
            avg_pos_qty = _ZERO
            avg_pos_kg = _ZERO
        weekday_rows.append(
            {
                "day_name": label,
                "total_shipments_kg": weekday_totals[idx]["shipments_kg"],
                "total_pos_qty": weekday_totals[idx]["pos_qty"],
                "total_pos_kg": weekday_totals[idx]["pos_kg"],
                "avg_shipments_kg": avg_shipments,
                "avg_pos_qty": avg_pos_qty,
                "avg_pos_kg": avg_pos_kg,
                "max_pos_qty": weekday_totals[idx]["max_pos_qty"],
                "min_pos_qty": weekday_totals[idx]["min_pos_qty"],
                "days": count,
            }
        )
        total_shipments += weekday_totals[idx]["shipments_kg"]
        total_pos_qty += weekday_totals[idx]["pos_qty"]
        if is_weight:
            total_pos_kg += weekday_totals[idx]["pos_kg"]
        total_days += count

    stock_kg = total_shipments + backlog_total - (total_pos_kg if is_weight else total_pos_qty)
    return {
        "group_name": group_display.get(group_key) or group_name,
        "weekday_rows": weekday_rows,
        "totals": {
            "shipments_kg": total_shipments,
            "backlog_kg": backlog_total,
            "pos_qty": total_pos_qty,
            "pos_kg": total_pos_kg,
            "stock_kg": stock_kg,
            "days": total_days,
        },
        "unit_label": unit_label,
        "pos_unit_label": pos_unit_label,
        "is_weight": is_weight,
    }


def add_stock_backlog(
    *,
    item_name: str,
    backlog_date,
    qty_kg,
    kind: str,
    note: str | None,
    created_by_user_id: int | None,
) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.stock_backlogs
                    (item_name, backlog_date, qty_kg, kind, note, created_by_user_id)
                VALUES
                    (%s, %s, %s, %s, %s, %s)
                RETURNING backlog_id
                """,
                (item_name, backlog_date, qty_kg, kind, note, created_by_user_id),
            )
            backlog_id = cursor.fetchone()[0]
        conn.commit()
    return backlog_id


def get_stock_backlog_rows(start_date=None, end_date=None, limit: int = 40) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            params = []
            query = """
                SELECT backlog_id, backlog_date, item_name, qty_kg, kind, note, created_at
                FROM office.stock_backlogs
                WHERE item_name IS NOT NULL AND item_name <> ''
            """
            query = _apply_date_filter(query, "backlog_date", start_date, end_date, params)
            query += " ORDER BY backlog_date DESC, backlog_id DESC LIMIT %s"
            params.append(limit)
            cursor.execute(query, params)
            return cursor.fetchall()


def get_stock_pos_mappings() -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    mapping_id,
                    pos_item_name,
                    stock_group,
                    unit,
                    estimated_grams_per_menu_unit,
                    note,
                    created_at
                FROM office.stock_pos_mappings
                ORDER BY stock_group, pos_item_name
                """
            )
            return cursor.fetchall()


def add_stock_pos_mapping(
    *,
    pos_item_name: str,
    stock_group: str,
    unit: str | None,
    estimated_grams_per_menu_unit=None,
    note: str | None,
    created_by_user_id: int | None,
) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT mapping_id
                FROM office.stock_pos_mappings
                WHERE lower(pos_item_name) = lower(%s)
                """,
                (pos_item_name,),
            )
            row = cursor.fetchone()
            if row:
                mapping_id = row[0]
                cursor.execute(
                    """
                    UPDATE office.stock_pos_mappings
                    SET stock_group = %s,
                        note = %s,
                        unit = COALESCE(%s, unit),
                        estimated_grams_per_menu_unit = COALESCE(%s, estimated_grams_per_menu_unit)
                    WHERE mapping_id = %s
                    """,
                    (stock_group, note, unit, estimated_grams_per_menu_unit, mapping_id),
                )
            else:
                cursor.execute(
                    """
                    INSERT INTO office.stock_pos_mappings
                        (pos_item_name, stock_group, unit, estimated_grams_per_menu_unit, note, created_by_user_id)
                    VALUES
                        (%s, %s, %s, %s, %s, %s)
                    RETURNING mapping_id
                    """,
                    (pos_item_name, stock_group, unit, estimated_grams_per_menu_unit, note, created_by_user_id),
                )
                mapping_id = cursor.fetchone()[0]
        conn.commit()
    return mapping_id


def delete_stock_pos_mapping(mapping_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM office.stock_pos_mappings
                WHERE mapping_id = %s
                """,
                (mapping_id,),
            )
            removed = cursor.rowcount > 0
        conn.commit()
    return removed


def update_stock_pos_mapping_unit(mapping_id: int, unit: str | None) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.stock_pos_mappings
                SET unit = %s
                WHERE mapping_id = %s
                """,
                (unit, mapping_id),
            )
            updated = cursor.rowcount > 0
        conn.commit()
    return updated


def delete_stock_backlog(backlog_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM office.stock_backlogs
                WHERE backlog_id = %s
                """,
                (backlog_id,),
            )
            removed = cursor.rowcount > 0
        conn.commit()
    return removed


def bulk_upsert_stock_pos_mappings(
    *,
    match_text: str,
    match_mode: str,
    stock_group: str,
    unit: str | None,
    note: str | None,
    created_by_user_id: int | None,
) -> int:
    if match_mode not in {"contains", "starts"}:
        match_mode = "contains"
    pattern = f"%{match_text}%"
    if match_mode == "starts":
        pattern = f"{match_text}%"

    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.stock_pos_mappings
                    (pos_item_name, stock_group, unit, note, created_by_user_id)
                SELECT DISTINCT
                    oi.item_name,
                    %s AS stock_group,
                    %s AS unit,
                    %s AS note,
                    %s AS created_by_user_id
                FROM public.order_items oi
                WHERE oi.item_name IS NOT NULL
                  AND oi.item_name <> ''
                  AND oi.item_name ILIKE %s
                ON CONFLICT (lower(pos_item_name)) DO UPDATE
                SET stock_group = EXCLUDED.stock_group,
                    note = EXCLUDED.note,
                    unit = COALESCE(EXCLUDED.unit, stock_pos_mappings.unit)
                """,
                (stock_group, unit, note, created_by_user_id, pattern),
            )
            affected = cursor.rowcount
        conn.commit()
    return affected
