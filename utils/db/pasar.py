from utils.db.auth import _conn
from datetime import date
from psycopg.rows import dict_row
import datetime
from flask_login import current_user

def record_market_purchase(
    purchase_date: date,
    item_rows: list,
    category_id: int,
    wallet_id: int,
    total_amount: float,
    note: str,
    source: str = "market",
    cycle_id: int = None,
):
    created_by_user_id = getattr(current_user, "user_id", None)
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    INSERT INTO office.purchases
                    (date, source, cycle_id, note, created_by_user_id, is_draft)
                    VALUES
                    (%s, %s, %s, %s, %s, FALSE)
                    RETURNING purchase_id
                    """, (purchase_date, source, cycle_id, note, created_by_user_id))
            purchase_id = cursor.fetchone()[0]

            for items in item_rows:
                cursor.execute("""
                        SELECT item_id FROM office.items
                        WHERE name = %s
                        LIMIT 1
                        """, (items[0],))
                row = cursor.fetchone()
                if row:
                    item_id = row[0]
                else:
                    cursor.execute("""
                            INSERT INTO office.items
                            (name, unit_default)
                            VALUES
                            (%s, %s)
                            RETURNING item_id
                            """, (items[0], items[1]))
                    item_id = cursor.fetchone()[0]

                cursor.execute("""
                        INSERT INTO office.purchase_lines
                        (purchase_id, item_id, item_name, unit, qty, price, note, category_id, created_by_user_id)
                        VALUES
                        (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        """, (purchase_id, item_id, items[0], items[1], items[2], items[3], items[4], category_id, created_by_user_id))

            cursor.execute("""
                    INSERT INTO office.wallet_transactions (
                        tx_date,
                        from_wallet_id,
                        to_wallet_id,
                        amount,
                        type,
                        description,
                        source_table,
                        source_id,
                        created_at,
                        created_by_user_id
                    )
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """, (purchase_date, wallet_id, None, total_amount, "pasar", note, "purchases", purchase_id, datetime.datetime.utcnow(), created_by_user_id))
        conn.commit()
    return purchase_id

def saveMarketRow(itemRow: list, purchase_id:int, category_id:int):
    created_by_user_id = getattr(current_user, "user_id", None)
    with _conn() as conn:
        with conn.cursor() as cursor:
            for items in itemRow: 
                item_id = getItemId(items[0])
                if item_id is None:
                    item_id = addItemId(items[0], items[1])
                cursor.execute("""
                        INSERT INTO office.purchase_lines
                        (purchase_id, item_id, item_name, unit, qty, price, note, category_id, created_by_user_id)
                        VALUES
                        (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        """, (purchase_id, item_id, items[0], items[1], items[2], items[3], items[4], category_id, created_by_user_id))
        conn.commit()

def clearMarketDraft(purchase_date: date):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                DELETE FROM office.purchases
                WHERE date = %s AND source = 'market' AND is_draft = TRUE
            """, (purchase_date,))
        conn.commit()

def saveMarketDraft(purchase_date: date, item_rows: list, note: str):
    created_by_user_id = getattr(current_user, "user_id", None)
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                DELETE FROM office.purchases
                WHERE date = %s AND source = 'market' AND is_draft = TRUE
            """, (purchase_date,))

            cursor.execute("""
                INSERT INTO office.purchases
                (date, source, cycle_id, note, created_by_user_id, is_draft)
                VALUES
                (%s, 'market', NULL, %s, %s, TRUE)
                RETURNING purchase_id
            """, (purchase_date, note, created_by_user_id))
            purchase_id = cursor.fetchone()[0]

            for items in item_rows:
                cursor.execute("""
                    SELECT item_id FROM office.items
                    WHERE name = %s
                    LIMIT 1
                """, (items[0],))
                row = cursor.fetchone()
                if row:
                    item_id = row[0]
                else:
                    cursor.execute("""
                        INSERT INTO office.items
                        (name, unit_default)
                        VALUES
                        (%s, %s)
                        RETURNING item_id
                    """, (items[0], items[1]))
                    item_id = cursor.fetchone()[0]

                cursor.execute("""
                    INSERT INTO office.purchase_lines
                    (purchase_id, item_id, item_name, unit, qty, price, note, category_id, created_by_user_id)
                    VALUES
                    (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """, (purchase_id, item_id, items[0], items[1], items[2], items[3], items[4], None, created_by_user_id))
        conn.commit()
    return purchase_id

def getMarketDraft(purchase_date: date):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT purchase_id, note
                FROM office.purchases
                WHERE date = %s AND source = 'market' AND is_draft = TRUE
                ORDER BY purchase_id DESC
                LIMIT 1
            """, (purchase_date,))
            row = cursor.fetchone()
            if not row:
                return None
            purchase_id, note = row
            cursor.execute("""
                SELECT item_name, unit, qty, price, note
                FROM office.purchase_lines
                WHERE purchase_id = %s
                ORDER BY line_id ASC
            """, (purchase_id,))
            rows = cursor.fetchall()
    mapped_rows = [[r[0], r[1], r[2], r[3], r[4]] for r in rows]
    return {"purchase_id": purchase_id, "note": note or "", "rows": mapped_rows}
            
def pastMarketPurhaseGroups(limit: int | None, start_date: date | None = None, end_date: date | None = None) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            base_query = """
                    SELECT 
                        p.purchase_id, 
                        p.date, 
                        p.note, 
                        COALESCE(SUM(pl.qty*pl.price)) AS total
                    FROM office.purchases p
                    INNER JOIN office.purchase_lines pl
                        ON p.purchase_id = pl.purchase_id
                    WHERE p.source = 'market'
                      AND COALESCE(p.is_draft, FALSE) = FALSE
            """
            params = []
            if start_date:
                base_query += " AND p.date >= %s"
                params.append(start_date)
            if end_date:
                base_query += " AND p.date <= %s"
                params.append(end_date)
            base_query += """
                    GROUP BY p.purchase_id, p.date, p.note
                    ORDER BY p.date DESC, p.purchase_id DESC
            """
            if limit:
                base_query += " LIMIT %s"
                params.append(limit)
            cursor.execute(base_query, tuple(params))
            return cursor.fetchall()
            
def addPurchaseGroup(purchase_date: date, source: str, cycle_id: int, note: str):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    INSERT INTO office.purchases
                    (date, source, cycle_id, note)
                    VALUES
                    (%s, %s, %s, %s)
                    RETURNING purchase_id
                    """, (purchase_date, source, cycle_id, note))
            purchase_id = cursor.fetchone()[0]
        conn.commit()
    return purchase_id

def getItemId(item_name: str) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT item_id FROM office.items
                    WHERE name = %s 
                    LIMIT 1      
                    """, (item_name,))
            row = cursor.fetchone()
            if row:
                return row[0]
            else:
                return None
        
def addItemId(item_name: str, unit:str) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    INSERT INTO office.items
                    (name, unit_default)
                    VALUES
                    (%s, %s)
                    RETURNING item_id
                    """, (item_name, unit))
            item_id = cursor.fetchone()[0]
        conn.commit()    
    return item_id

def marketAlreadyFilled(date: date) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT 1 FROM office.purchases
                    WHERE date = %s AND source='market'
                      AND COALESCE(is_draft, FALSE) = FALSE
                    """, (date,))
            row = cursor.fetchone()
            if row:
                return True
            return False
        
def insertMarketTransaction(tx_date: date, from_wallet_id:int, amount: float, description: str, created_by_user_id:int ):
    created_by = created_by_user_id or getattr(current_user, "user_id", None)
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    INSERT INTO office.wallet_transactions(
                        tx_date, 
                        from_wallet_id, 
                        to_wallet_id,
                        amount,
                        type,
                        description,
                        source_table,
                        source_id,
                        created_at,
                        created_by_user_id)
                    VALUES(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) 
                    """, (tx_date, from_wallet_id, None, amount, 'pasar', description, 'office.purchases', None, datetime.datetime.utcnow(), created_by))
            conn.commit()
            
def getMarketRow(date: date) -> tuple:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT
                        pl.item_id,
                        pl.item_name,
                        pl.unit,
                        pl.qty,
                        pl.price,
                        pl.note,
                        pl.category_id,
                        COALESCE(u.full_name, u.username) AS created_by,
                        p.purchase_id,
                        p.note
                    FROM office.purchase_lines as pl
                    INNER JOIN office.purchases p
                        ON pl.purchase_id = p.purchase_id
                    LEFT JOIN office.users u
                        ON u.user_id = COALESCE(pl.created_by_user_id, p.created_by_user_id)
                    WHERE p.date = %s
                      AND p.source = 'market'
                      AND COALESCE(p.is_draft, FALSE) = FALSE
                    """, (date,))
            return cursor.fetchall()
