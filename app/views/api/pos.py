from . import api_bp
from flask_login import login_required
from flask import request, jsonify
from sqlalchemy import text

from app import db


@api_bp.get("/pos/menu")
@login_required
def api_pos_menu_suggestions():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])

    query = """
        SELECT DISTINCT
            oi.item_name AS name
        FROM public.order_items oi
        WHERE oi.item_name IS NOT NULL
          AND oi.item_name <> ''
          AND oi.item_name ILIKE :pattern
        ORDER BY oi.item_name ASC
        LIMIT 10
    """

    rows = db.session.execute(text(query), {"pattern": f"%{q}%"}).mappings().all()
    return jsonify([{"name": row["name"]} for row in rows])


@api_bp.get("/pos/menu/all")
@login_required
def api_pos_menu_all():
    query = """
        SELECT DISTINCT
            oi.item_name AS name
        FROM public.order_items oi
        WHERE oi.item_name IS NOT NULL
          AND oi.item_name <> ''
        ORDER BY oi.item_name ASC
    """
    rows = db.session.execute(text(query)).mappings().all()
    return jsonify([{"name": row["name"]} for row in rows])
