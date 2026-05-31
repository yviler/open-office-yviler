from .auth import _conn
from decimal import Decimal
from flask_login import current_user


def _sync_vendor_items_from_order_lines_cursor(cursor, vendor_id: int | None = None) -> int:
    vendor_filter = ""
    params: list = []
    if vendor_id is not None:
        vendor_filter = "AND vol.vendor_id = %s"
        params.append(vendor_id)

    cursor.execute(
        f"""
        WITH candidates AS (
            SELECT DISTINCT ON (vol.vendor_id, lower(trim(vol.item_name)))
                vol.vendor_id,
                trim(vol.item_name) AS item_name,
                vol.price
            FROM office.vendor_order_lines vol
            WHERE vol.item_name IS NOT NULL
              AND trim(vol.item_name) <> ''
              {vendor_filter}
            ORDER BY vol.vendor_id, lower(trim(vol.item_name)), vol.order_date DESC, vol.line_id DESC
        )
        INSERT INTO office.vendor_items (vendor_id, item_id, item_name, default_price, is_active)
        SELECT
            c.vendor_id,
            i.item_id,
            c.item_name,
            c.price,
            TRUE
        FROM candidates c
        LEFT JOIN office.items i
            ON lower(i.name) = lower(c.item_name)
        WHERE NOT EXISTS (
            SELECT 1
            FROM office.vendor_items vi
            LEFT JOIN office.items vi_item
                ON vi_item.item_id = vi.item_id
            WHERE vi.vendor_id = c.vendor_id
              AND lower(COALESCE(vi_item.name, vi.item_name)) = lower(c.item_name)
        )
        """,
        tuple(params),
    )
    return cursor.rowcount if cursor.rowcount is not None and cursor.rowcount > 0 else 0

def getVendorList() -> list:
    vendors = []
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT vendor_id, name, contact_person, phone, is_active, note
                    FROM office.vendors    
                    """)
            rows = cursor.fetchall()
        for r in rows:
            vendors.append({
                "vendor_id":r[0],
                "name": r[1],
                "contact_person": r[2],
                "phone":r[3],
                "is_active":r[4],
                "note":r[5]
            })
        return vendors
    
def getVendorData(vendor_id: int) -> dict:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT * FROM office.vendors
                    WHERE vendor_id = %s
                    """, (vendor_id, ))
            row = cursor.fetchone()
            vendor={
                "vendor_id":row[0],
                "name": row[1],
                "contact_person": row[2],
                "phone":row[3],
                "address":row[4],
                "is_active":row[5],
                "note":row[6]
            }
        return vendor
    
def updateVendorData(vendor_id:int, name:str, contact_person:str, phone: int, address: str, is_active: bool, note:str):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    UPDATE office.vendors
                    SET name= %s,
                        contact_person= %s,
                        phone= %s,
                        address= %s,
                        is_active= %s,
                        note= %s
                    WHERE vendor_id = %s
                """, (name, contact_person, phone, address, is_active, note, vendor_id))
            conn.commit()

def getActiveVendorList() -> list:
    vendors = []
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT vendor_id, name, contact_person, phone, is_active, note
                    FROM office.vendors
                    WHERE is_active = True
                    """)
            rows = cursor.fetchall()
        for r in rows:
            vendors.append({
                "vendor_id":r[0],
                "name": r[1],
                "contact_person": r[2],
                "phone":r[3],
                "is_active":r[4],
                "note":r[5]
            })
        return vendors
    
def addVendor(name:str, contact:str, phone:int, address:str, is_active:bool, note:str):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO office.vendors
                (name, contact_person, phone, address, is_active, note)
                VALUES
                (%s, %s, %s, %s, %s, %s)
                """, (name, contact, phone, address, is_active, note))
        conn.commit()
    

def vendor_outstanding_amount(vendor_id: int) -> Decimal:
    with _conn() as conn:
        with conn.cursor() as cursor:
            # 1) Fully unpaid = sum of bill.amount where status=unpaid
            cursor.execute("""
                SELECT COALESCE(SUM(b.amount), 0)
                FROM office.bills b
                WHERE b.vendor_id = %s AND b.status = 'unpaid'
            """, (vendor_id,))
            fully_unpaid = cursor.fetchone()[0] or 0

            # 2) Partial unpaid = sum over bills of (bill.amount - total_paid_for_that_bill)
            cursor.execute("""
                SELECT COALESCE(SUM(t.remaining), 0)
                FROM (
                    SELECT
                        b.bill_id,
                        GREATEST(b.amount - COALESCE(SUM(bp.amount), 0), 0) AS remaining
                    FROM office.bills b
                    LEFT JOIN office.bill_payments bp
                        ON bp.bill_id = b.bill_id
                    WHERE b.vendor_id = %s
                      AND b.status = 'partial'
                    GROUP BY b.bill_id, b.amount
                ) t
            """, (vendor_id,))
            partial_unpaid = cursor.fetchone()[0] or 0

            return Decimal(fully_unpaid) + Decimal(partial_unpaid)


def vendor_credit_balance(vendor_id: int) -> Decimal:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT COALESCE(SUM(vc.remaining_amount), 0)
                FROM office.vendor_credits vc
                WHERE vc.vendor_id = %s
                  AND vc.remaining_amount > 0
                """,
                (vendor_id,),
            )
            row = cursor.fetchone()
    return Decimal((row[0] if row else 0) or 0)


def get_vendor_items(vendor_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    vi.vendor_item_id,
                    COALESCE(i.name, vi.item_name) AS name,
                    i.unit_default AS unit,
                    vi.default_price,
                    vi.is_active,
                    vi.stock_group
                FROM office.vendor_items vi
                LEFT JOIN office.items i
                    ON i.item_id = vi.item_id
                WHERE vi.vendor_id = %s
                ORDER BY COALESCE(i.name, vi.item_name) ASC
                """,
                (vendor_id,),
            )
            rows = cursor.fetchall()
    return [
        {
            "vendor_item_id": row[0],
            "name": row[1],
            "unit": row[2],
            "default_price": row[3],
            "is_active": row[4],
            "stock_group": row[5],
        }
        for row in rows
    ]


def sync_vendor_items_from_order_lines(vendor_id: int | None = None) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            inserted = _sync_vendor_items_from_order_lines_cursor(cursor, vendor_id=vendor_id)
        conn.commit()
    return inserted


def update_vendor_item_group(vendor_item_id: int, stock_group: str | None) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.vendor_items
                SET stock_group = %s
                WHERE vendor_item_id = %s
                """,
                (stock_group, vendor_item_id),
            )
            updated = cursor.rowcount > 0
        conn.commit()
    return updated


def get_vendor_stock_groups() -> list[str]:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT DISTINCT stock_group
                FROM office.vendor_items
                WHERE stock_group IS NOT NULL AND stock_group <> ''
                ORDER BY stock_group
                """
            )
            return [row[0] for row in cursor.fetchall()]


def update_vendor_items_group_by_match(
    vendor_id: int,
    match_text: str,
    stock_group: str | None,
) -> int:
    pattern = f"%{match_text}%"
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.vendor_items vi
                SET stock_group = %s
                WHERE vi.vendor_id = %s
                  AND lower(
                    COALESCE(
                        (SELECT i.name FROM office.items i WHERE i.item_id = vi.item_id),
                        vi.item_name
                    )
                  ) LIKE lower(%s)
                """,
                (stock_group, vendor_id, pattern),
            )
            updated = cursor.rowcount
        conn.commit()
    return updated

def get_vendor_bills(vendor_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT bill_id, bill_date, amount, status, description
                FROM office.bills
                WHERE vendor_id = %s
                ORDER BY bill_date DESC, bill_id DESC
                """,
                (vendor_id,),
            )
            rows = cursor.fetchall()
    return [
        {
            "bill_id": row[0],
            "bill_date": row[1],
            "amount": row[2],
            "status": row[3],
            "description": row[4],
        }
        for row in rows
    ]


def get_vendor_order_lines(vendor_id: int, limit: int | None = 50) -> list[dict]:
    with _conn() as conn:
        with conn.cursor() as cursor:
            base_query = """
                SELECT line_id, order_date, item_name, unit, qty, price, note, bill_id
                FROM office.vendor_order_lines
                WHERE vendor_id = %s
                ORDER BY order_date DESC, line_id DESC
            """
            params = [vendor_id]
            if limit:
                base_query += " LIMIT %s"
                params.append(limit)
            cursor.execute(base_query, tuple(params))
            rows = cursor.fetchall()
    return [
        {
            "line_id": row[0],
            "order_date": row[1],
            "item_name": row[2],
            "unit": row[3],
            "qty": row[4],
            "price": row[5],
            "note": row[6],
            "bill_id": row[7],
        }
        for row in rows
    ]


def get_vendor_unpaid_order_lines(vendor_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    vol.order_date,
                    vol.item_name,
                    vol.qty,
                    vol.unit,
                    vol.price,
                    (vol.qty * vol.price) AS total
                FROM office.vendor_order_lines vol
                JOIN office.bills b
                    ON b.bill_id = vol.bill_id
                WHERE vol.vendor_id = %s
                  AND b.status IN ('unpaid', 'partial')
                ORDER BY vol.order_date DESC, vol.line_id DESC
                """,
                (vendor_id,),
            )
            rows = cursor.fetchall()
    return [
        {
            "date": row[0],
            "item_name": row[1],
            "qty": row[2],
            "unit": row[3],
            "price": row[4],
            "total": row[5],
        }
        for row in rows
    ]


def create_vendor_bills(order_date, item_rows: list, session_note: str = "") -> list[int]:
    if not item_rows:
        return []
    created_by_user_id = getattr(current_user, "user_id", None)
    grouped = {}
    for row in item_rows:
        vendor_id = row["vendor_id"]
        grouped.setdefault(vendor_id, []).append(row)

    bill_ids = []
    with _conn() as conn:
        with conn.cursor() as cursor:
            for vendor_id, rows in grouped.items():
                total = sum(
                    (r["qty"] * r["price"] for r in rows),
                    Decimal("0"),
                )
                description = (
                    session_note
                    if session_note
                    else f"Order vendor {order_date.isoformat()}"
                )
                cursor.execute(
                    """
                    INSERT INTO office.bills
                        (vendor_id, bill_date, amount, currency, description, status, created_by_user_id)
                    VALUES
                        (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING bill_id
                    """,
                    (vendor_id, order_date, total, "IDR", description, "unpaid", created_by_user_id),
                )
                bill_id = cursor.fetchone()[0]
                bill_ids.append(bill_id)

                for row in rows:
                    cursor.execute(
                        """
                        INSERT INTO office.vendor_order_lines
                            (bill_id, vendor_id, order_date, item_name, unit, qty, price, note, created_by_user_id)
                        VALUES
                            (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            bill_id,
                            vendor_id,
                            order_date,
                            row["item_name"],
                            row.get("unit"),
                            row["qty"],
                            row["price"],
                            row.get("note"),
                            created_by_user_id,
                        ),
                    )
                _sync_vendor_items_from_order_lines_cursor(cursor, vendor_id=vendor_id)
        conn.commit()
    return bill_ids


def delete_vendor_unpaid_orders(vendor_id: int) -> dict:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT bill_id
                FROM office.bills
                WHERE vendor_id = %s AND status = 'unpaid'
                """,
                (vendor_id,),
            )
            bill_ids = [row[0] for row in cursor.fetchall()]
            if not bill_ids:
                return {"bill_count": 0, "line_count": 0, "approval_count": 0}

            cursor.execute(
                """
                SELECT line_id
                FROM office.vendor_order_lines
                WHERE bill_id = ANY(%s)
                """,
                (bill_ids,),
            )
            line_ids = [row[0] for row in cursor.fetchall()]

            approval_count = 0
            if line_ids:
                cursor.execute(
                    """
                    DELETE FROM office.approval_requests
                    WHERE entity_type = 'vendor_order_line'
                      AND entity_id = ANY(%s)
                    """,
                    (line_ids,),
                )
                approval_count = cursor.rowcount

            cursor.execute(
                """
                DELETE FROM office.vendor_order_lines
                WHERE bill_id = ANY(%s)
                """,
                (bill_ids,),
            )
            line_count = cursor.rowcount

            cursor.execute(
                """
                DELETE FROM office.bill_attachments
                WHERE bill_id = ANY(%s)
                """,
                (bill_ids,),
            )
            cursor.execute(
                """
                DELETE FROM office.bill_payments
                WHERE bill_id = ANY(%s)
                """,
                (bill_ids,),
            )
            cursor.execute(
                """
                DELETE FROM office.bills
                WHERE bill_id = ANY(%s)
                """,
                (bill_ids,),
            )
            bill_count = cursor.rowcount
        conn.commit()
    return {
        "bill_count": bill_count,
        "line_count": line_count,
        "approval_count": approval_count,
    }
