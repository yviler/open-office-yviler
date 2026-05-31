from ..api import api_bp
from flask_login import login_required
from flask import request, jsonify, flash
from app import db
from sqlalchemy import text
from utils.db.pasar import getItemId
from utils.db.auth import _conn

@api_bp.get("/pasar/items")
@login_required
def api_item_suggestions():
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])
    
    rows = db.session.execute(
        text("""
            SELECT item_id, name, unit_default
            FROM office.items
            WHERE name ILIKE :prefix || '%'
            ORDER BY name ASC
            LIMIT 10
        """),
        {"prefix": q}
    ).mappings().all()
    
    return jsonify([
        {"item_id": r["item_id"], "name": r["name"], "unit_default": r["unit_default"]}
        for r in rows
    ])
    
@api_bp.get("/pasar/price")
@login_required
def api_price_history():
    item_name = (request.args.get("item") or "")
    item_id = getItemId(item_name)
    if item_id == None:
        return jsonify({
            "item_id": None, "item_name": item_name, "mean_price": 0, "pastTenPrices": []
        })
        
    with _conn() as conn:
        with conn.cursor() as cursor:
            #Get average
            cursor.execute("""
                    SELECT AVG(price)
                    FROM office.purchase_lines
                    WHERE item_id = %s
                    """, (item_id, ))
            rows = cursor.fetchone()
            mean = rows[0] if rows and rows[0] is not None else 0 
            mean_float = float(mean)
        
            #Get price of past 10 purchase
            cursor.execute("""
                    SELECT price
                    FROM office.purchase_lines
                    WHERE item_id = %s
                    ORDER BY purchase_id DESC
                    LIMIT 10
                     """, (item_id, ))
            rows = cursor.fetchall()
            pastTenPrices = [float(r[0]) for r in rows]
        
        return jsonify(
            {
                "item_id": item_id, "item_name": item_name, "mean_price": mean_float, "past_10_price": pastTenPrices
            }
        )