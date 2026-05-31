from datetime import date
from decimal import Decimal

from psycopg.rows import dict_row
from flask_login import current_user

from utils.db.auth import _conn

CASHIER_SOURCE = "cashier"
CARRYOVER_TITLE = "Kekurangan cash kemarin"
CARRYOVER_NOTE_PREFIX = "carryover_from:"


def is_carryover_row(title: str | None, note: str | None) -> bool:
    return (note or "").startswith(CARRYOVER_NOTE_PREFIX)

def record_cashier_expenses(
    *,
    purchase_date: date,
    rows: list[dict],
    note: str | None,
    wallet_id: int | None,
):
    created_by_user_id = getattr(current_user, "user_id", None)
    total_for_wallet = Decimal("0")
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.purchases
                    (date, source, cycle_id, note, created_by_user_id, is_draft)
                VALUES
                    (%s, %s, NULL, %s, %s, FALSE)
                RETURNING purchase_id
                """,
                (purchase_date, CASHIER_SOURCE, note, created_by_user_id),
            )
            purchase_id = cursor.fetchone()[0]

            for row in rows:
                title = row.get("title")
                description = row.get("description")
                amount = row.get("amount")
                is_carryover = row.get("is_carryover", False)

                cursor.execute(
                    """
                    INSERT INTO office.purchase_lines
                        (purchase_id, item_id, item_name, unit, qty, price, note, category_id, created_by_user_id)
                    VALUES
                        (%s, NULL, %s, NULL, %s, %s, %s, NULL, %s)
                    """,
                    (
                        purchase_id,
                        title,
                        Decimal("1"),
                        amount,
                        description,
                        created_by_user_id,
                    ),
                )

                if not is_carryover:
                    total_for_wallet += amount

            if wallet_id and total_for_wallet > 0:
                cursor.execute(
                    """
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
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW(), %s)
                    """,
                    (
                        purchase_date,
                        wallet_id,
                        None,
                        total_for_wallet,
                        "cashier_expense",
                        note or "Pengeluaran kasir",
                        "purchases",
                        purchase_id,
                        created_by_user_id,
                    ),
                )
        conn.commit()
    return purchase_id


def get_sales_cash_total(purchase_date: date) -> Decimal:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                WITH base_cash AS (
                    SELECT COALESCE(SUM(COALESCE(amount, 0) + COALESCE(dp_applied_amount, 0)), 0) AS total
                    FROM payments
                    WHERE COALESCE(is_refund, FALSE) = FALSE
                      AND COALESCE(is_dp, FALSE) = FALSE
                      AND LOWER(COALESCE(method, '')) = 'cash'
                      AND paid_at::date = %s
                ),
                refunds AS (
                    SELECT COALESCE(SUM(ABS(COALESCE(r.amount, 0))), 0) AS total
                    FROM payments r
                    LEFT JOIN payments orig ON orig.id = r.refund_of
                    WHERE COALESCE(r.is_refund, FALSE) = TRUE
                      AND COALESCE(orig.is_dp, FALSE) = FALSE
                      AND COALESCE(orig.paid_at, r.paid_at)::date = %s
                      AND LOWER(COALESCE(orig.method, r.method, '')) = 'cash'
                )
                SELECT (SELECT total FROM base_cash) - (SELECT total FROM refunds)
                """,
                (purchase_date, purchase_date),
            )
            row = cursor.fetchone()
            if not row:
                return Decimal("0")
            return Decimal(row[0] or 0)


def get_cashier_daily_totals(
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            query = """
                SELECT
                    p.date,
                    COALESCE(SUM(pl.qty * pl.price), 0) AS total,
                    COUNT(pl.line_id) AS line_count
                FROM office.purchases p
                INNER JOIN office.purchase_lines pl
                    ON p.purchase_id = pl.purchase_id
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
            """
            params = [CASHIER_SOURCE]
            if start_date:
                query += " AND p.date >= %s"
                params.append(start_date)
            if end_date:
                query += " AND p.date <= %s"
                params.append(end_date)
            query += " GROUP BY p.date ORDER BY p.date DESC"
            cursor.execute(query, tuple(params))
            return cursor.fetchall()


def get_cashier_day_summary(purchase_date: date) -> dict | None:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(pl.qty * pl.price), 0) AS total,
                    COUNT(pl.line_id) AS line_count
                FROM office.purchases p
                INNER JOIN office.purchase_lines pl
                    ON p.purchase_id = pl.purchase_id
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
                  AND p.date = %s
                """,
                (CASHIER_SOURCE, purchase_date),
            )
            return cursor.fetchone()


def get_cashier_lines(purchase_date: date) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    pl.line_id,
                    pl.item_name,
                    pl.qty,
                    pl.price,
                    pl.note,
                    COALESCE(u.full_name, u.username) AS created_by,
                    p.purchase_id,
                    p.note AS purchase_note,
                    p.date
                FROM office.purchase_lines pl
                INNER JOIN office.purchases p
                    ON pl.purchase_id = p.purchase_id
                LEFT JOIN office.users u
                    ON u.user_id = COALESCE(pl.created_by_user_id, p.created_by_user_id)
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
                  AND p.date = %s
                ORDER BY pl.line_id ASC
                """,
                (CASHIER_SOURCE, purchase_date),
            )
            return cursor.fetchall()


def get_cashier_line(line_id: int) -> dict | None:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    pl.line_id,
                    pl.item_name,
                    pl.qty,
                    pl.price,
                    pl.note,
                    p.purchase_id,
                    p.date,
                    COALESCE(u.full_name, u.username) AS created_by
                FROM office.purchase_lines pl
                INNER JOIN office.purchases p
                    ON pl.purchase_id = p.purchase_id
                LEFT JOIN office.users u
                    ON u.user_id = COALESCE(pl.created_by_user_id, p.created_by_user_id)
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
                  AND pl.line_id = %s
                LIMIT 1
                """,
                (CASHIER_SOURCE, line_id),
            )
            return cursor.fetchone()


def cashier_carryover_exists(purchase_date: date) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT 1
                FROM office.purchases p
                INNER JOIN office.purchase_lines pl
                    ON p.purchase_id = pl.purchase_id
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
                  AND p.date = %s
                  AND pl.note LIKE %s
                LIMIT 1
                """,
                (
                    CASHIER_SOURCE,
                    purchase_date,
                    f"{CARRYOVER_NOTE_PREFIX}%",
                ),
            )
            return cursor.fetchone() is not None


def get_cashier_wallet_total(purchase_id: int) -> Decimal:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT COALESCE(SUM(pl.qty * pl.price), 0)
                FROM office.purchase_lines pl
                INNER JOIN office.purchases p
                    ON p.purchase_id = pl.purchase_id
                WHERE p.source = %s
                  AND COALESCE(p.is_draft, FALSE) = FALSE
                  AND pl.purchase_id = %s
                  AND COALESCE(pl.note, '') NOT LIKE %s
                """,
                (
                    CASHIER_SOURCE,
                    purchase_id,
                    f"{CARRYOVER_NOTE_PREFIX}%",
                ),
            )
            row = cursor.fetchone()
            if not row:
                return Decimal("0")
            return Decimal(row[0] or 0)


def update_cashier_wallet_tx(purchase_id: int, total_amount: Decimal):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.wallet_transactions
                SET amount = %s
                WHERE source_table = 'purchases'
                  AND source_id = %s
                  AND type = 'cashier_expense'
                """,
                (total_amount, purchase_id),
            )
        conn.commit()
