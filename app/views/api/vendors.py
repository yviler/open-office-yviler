from . import api_bp
from flask_login import login_required
from flask import request, jsonify
from sqlalchemy import text

from app import db

@api_bp.get("/vendor/items")
@login_required
def api_vendor_item_suggestions():
    q = (request.args.get("q") or "").strip()
    vendor_id_raw = request.args.get("vendor_id")

    vendor_id = None
    if vendor_id_raw:
        try:
            vendor_id = int(vendor_id_raw)
        except (TypeError, ValueError):
            vendor_id = None
    if len(q) < 2 and vendor_id is None:
        return jsonify([])

    query = """
        SELECT
            vi.vendor_item_id,
            vi.item_id,
            COALESCE(i.name, vi.item_name) AS name,
            COALESCE(i.unit_default, '') AS unit_default,
            vi.default_price
        FROM office.vendor_items vi
        LEFT JOIN office.items i
            ON i.item_id = vi.item_id
        WHERE vi.is_active = TRUE
          AND COALESCE(i.name, vi.item_name) ILIKE :prefix || '%'
    """
    params = {"prefix": q}
    if vendor_id is not None:
        query += " AND vi.vendor_id = :vendor_id"
        params["vendor_id"] = vendor_id
    query += " ORDER BY COALESCE(i.name, vi.item_name) ASC LIMIT 10"

    rows = db.session.execute(text(query), params).mappings().all()

    return jsonify(
        [
            {
                "vendor_item_id": row["vendor_item_id"],
                "item_id": row["item_id"],
                "name": row["name"],
                "unit_default": row["unit_default"],
                "default_price": row["default_price"],
            }
            for row in rows
        ]
    )
