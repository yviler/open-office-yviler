from decimal import Decimal

from psycopg.rows import dict_row

from utils.db.auth import _conn
from utils.db.cashier import CARRYOVER_NOTE_PREFIX


def get_pos_gross_daily(start_date, end_date):
    query = """
        WITH bounds AS (
            SELECT %s::date AS start_date, %s::date AS end_date
        ),
        days AS (
            SELECT generate_series(start_date, end_date, interval '1 day')::date AS d
            FROM bounds
        ),
        base AS (
            SELECT
                paid_at::date AS d,
                SUM(COALESCE(amount, 0) + COALESCE(dp_applied_amount, 0))::numeric AS gross
            FROM payments p, bounds b
            WHERE COALESCE(p.is_refund, false) = false
              AND COALESCE(p.is_dp, false) = false
              AND p.paid_at::date BETWEEN b.start_date AND b.end_date
            GROUP BY 1
        ),
        refunds AS (
            SELECT
                COALESCE(orig.paid_at, p.paid_at)::date AS d,
                SUM(ABS(COALESCE(p.amount, 0)))::numeric AS refunds
            FROM payments p
            LEFT JOIN payments orig ON orig.id = p.refund_of,
            bounds b
            WHERE COALESCE(p.is_refund, false) = true
              AND LOWER(COALESCE(p.method, '')) = 'refund'
              AND COALESCE(orig.is_dp, false) = false
              AND COALESCE(orig.paid_at, p.paid_at)::date BETWEEN b.start_date AND b.end_date
            GROUP BY 1
        ),
        reopens AS (
            SELECT
                COALESCE(orig.paid_at, p.paid_at)::date AS d,
                SUM(ABS(COALESCE(p.amount, 0)))::numeric AS reopens
            FROM payments p
            LEFT JOIN payments orig ON orig.id = p.refund_of,
            bounds b
            WHERE COALESCE(p.is_refund, false) = true
              AND LOWER(COALESCE(p.method, '')) <> 'refund'
              AND COALESCE(orig.is_dp, false) = false
              AND COALESCE(orig.paid_at, p.paid_at)::date BETWEEN b.start_date AND b.end_date
            GROUP BY 1
        )
        SELECT
            days.d AS date,
            COALESCE(base.gross, 0)
              - COALESCE(refunds.refunds, 0)
              - COALESCE(reopens.reopens, 0) AS income
        FROM days
        LEFT JOIN base ON base.d = days.d
        LEFT JOIN refunds ON refunds.d = days.d
        LEFT JOIN reopens ON reopens.d = days.d
        ORDER BY days.d
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (start_date, end_date))
            rows = cursor.fetchall()
    daily = []
    for row in rows:
        daily.append(
            {
                "date": row["date"],
                "income": Decimal(row["income"] or 0),
            }
        )
    return daily


def _fetch_columns(cursor, table_name: str, schema: str = "public") -> set[str]:
    cursor.execute(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = %s AND table_name = %s
        """,
        (schema, table_name),
    )
    return {row[0] for row in cursor.fetchall()}


def get_pos_outstanding_total() -> Decimal:
    """
    Outstanding income from POS (open/unpaid tables).
    Tries multiple schemas/tables defensively and returns 0 if unavailable.
    """
    with _conn() as conn:
        with conn.cursor() as cursor:
            try:
                for table_name in ("orders", "table_orders", "pos_orders"):
                    order_cols = _fetch_columns(cursor, table_name)
                    if not order_cols:
                        continue
                    amount_candidates = [
                        "total_amount",
                        "grand_total",
                        "total",
                        "total_price",
                        "final_total",
                        "amount",
                    ]
                    amount_col = next(
                        (col for col in amount_candidates if col in order_cols), None
                    )
                    if amount_col:
                        conditions = []
                        if "paid_at" in order_cols:
                            conditions.append("paid_at IS NULL")
                        if "is_paid" in order_cols:
                            conditions.append("COALESCE(is_paid, false) = false")
                        if "status" in order_cols:
                            conditions.append(
                                "LOWER(COALESCE(status, '')) NOT IN ('paid','closed','done','void','cancelled')"
                            )
                        if "is_void" in order_cols:
                            conditions.append("COALESCE(is_void, false) = false")
                        if "voided_at" in order_cols:
                            conditions.append("voided_at IS NULL")
                        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
                        cursor.execute(
                            f"""
                            SELECT COALESCE(SUM(COALESCE({amount_col}, 0)), 0)::numeric
                            FROM public.{table_name}
                            {where_clause}
                            """
                        )
                        row = cursor.fetchone()
                        return Decimal(row[0] or 0)
            except Exception:
                pass

            try:
                for table_name in ("order_items", "table_order_items", "pos_order_items"):
                    item_cols = _fetch_columns(cursor, table_name)
                    if not item_cols:
                        continue
                    amount_expr = None
                    if "subtotal" in item_cols:
                        amount_expr = "subtotal"
                    elif "total" in item_cols:
                        amount_expr = "total"
                    elif "price" in item_cols and "qty" in item_cols:
                        void_expr = "COALESCE(void_qty, 0)" if "void_qty" in item_cols else "0"
                        amount_expr = f"(GREATEST(COALESCE(qty, 0) - {void_expr}, 0) * COALESCE(price, 0))"
                    if amount_expr:
                        conditions = []
                        if "status" in item_cols:
                            conditions.append(
                                "LOWER(COALESCE(status, '')) NOT IN ('paid','void','cancelled')"
                            )
                        if "is_void" in item_cols:
                            conditions.append("COALESCE(is_void, false) = false")
                        if "voided_at" in item_cols:
                            conditions.append("voided_at IS NULL")
                        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
                        cursor.execute(
                            f"""
                            SELECT COALESCE(SUM(COALESCE({amount_expr}, 0)), 0)::numeric
                            FROM public.{table_name}
                            {where_clause}
                            """
                        )
                        row = cursor.fetchone()
                        return Decimal(row[0] or 0)
            except Exception:
                pass

    return Decimal("0")


def get_wallet_expense_daily(start_date, end_date):
    query = """
        SELECT
            tx_date AS date,
            SUM(wt.amount)::numeric AS expense
        FROM office.wallet_transactions wt
        LEFT JOIN office.bills b
            ON wt.source_table = 'bills' AND wt.source_id = b.bill_id
        WHERE wt.from_wallet_id IS NOT NULL
          AND wt.type <> 'transfer'
          AND wt.tx_date BETWEEN %s AND %s
          AND NOT (
              wt.type = 'bill_payment'
              AND wt.source_table = 'bills'
              AND b.status = 'cancelled'
          )
        GROUP BY tx_date
        ORDER BY tx_date
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (start_date, end_date))
            rows = cursor.fetchall()
    daily = []
    for row in rows:
        daily.append(
            {
                "date": row["date"],
                "expense": Decimal(row["expense"] or 0),
            }
        )
    return daily


def get_cashier_expense_daily(start_date, end_date):
    query = """
        SELECT
            p.date AS date,
            SUM(pl.qty * pl.price)::numeric AS expense
        FROM office.purchases p
        JOIN office.purchase_lines pl
            ON p.purchase_id = pl.purchase_id
        WHERE p.source = 'cashier'
          AND COALESCE(p.is_draft, FALSE) = FALSE
          AND p.date BETWEEN %s AND %s
        GROUP BY p.date
        ORDER BY p.date
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (start_date, end_date))
            rows = cursor.fetchall()
    daily = []
    for row in rows:
        daily.append(
            {
                "date": row["date"],
                "expense": Decimal(row["expense"] or 0),
            }
        )
    return daily


def get_expense_breakdown(start_date, end_date):
    label_map = {
        "pasar": "Pasar",
        "bill_payment": "Tagihan/Vendor",
        "salary": "Gaji",
        "adjustment": "Penyesuaian",
        "other": "Lainnya",
        "cashier_expense": "Kasir",
    }
    breakdown = {}
    query = """
        SELECT wt.type, SUM(wt.amount)::numeric AS total
        FROM office.wallet_transactions wt
        LEFT JOIN office.bills b
            ON wt.source_table = 'bills' AND wt.source_id = b.bill_id
        WHERE wt.from_wallet_id IS NOT NULL
          AND wt.type <> 'transfer'
          AND wt.tx_date BETWEEN %s AND %s
          AND NOT (
              wt.type = 'bill_payment'
              AND wt.source_table = 'bills'
              AND b.status = 'cancelled'
          )
        GROUP BY type
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (start_date, end_date))
            rows = cursor.fetchall()
    for row in rows:
        label = label_map.get(row["type"], row["type"])
        breakdown[label] = breakdown.get(label, Decimal("0")) + Decimal(
            row["total"] or 0
        )

    cashier_query = """
        SELECT COALESCE(SUM(pl.qty * pl.price), 0)::numeric AS total
        FROM office.purchases p
        JOIN office.purchase_lines pl
            ON p.purchase_id = pl.purchase_id
        WHERE p.source = 'cashier'
          AND COALESCE(p.is_draft, FALSE) = FALSE
          AND p.date BETWEEN %s AND %s
    """
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(cashier_query, (start_date, end_date))
            row = cursor.fetchone()
    cashier_total = Decimal((row[0] if row else 0) or 0)
    if cashier_total > 0:
        breakdown["Kasir"] = breakdown.get("Kasir", Decimal("0")) + cashier_total

    ordered_labels = [
        "Pasar",
        "Tagihan/Vendor",
        "Gaji",
        "Kasir",
        "Penyesuaian",
        "Lainnya",
    ]
    items = []
    for label in ordered_labels:
        if label in breakdown:
            items.append({"label": label, "amount": breakdown[label]})
    for label, amount in sorted(
        breakdown.items(), key=lambda x: x[1], reverse=True
    ):
        if label in ordered_labels:
            continue
        items.append({"label": label, "amount": amount})
    return items


def get_pos_gross_for_date(target_date):
    query = """
        WITH base AS (
            SELECT
                COALESCE(SUM(COALESCE(amount, 0) + COALESCE(dp_applied_amount, 0)), 0)::numeric AS gross
            FROM payments
            WHERE COALESCE(is_refund, false) = false
              AND COALESCE(is_dp, false) = false
              AND paid_at::date = %s
        ),
        refunds AS (
            SELECT
                COALESCE(SUM(ABS(COALESCE(p.amount, 0))), 0)::numeric AS refunds
            FROM payments p
            LEFT JOIN payments orig ON orig.id = p.refund_of
            WHERE COALESCE(p.is_refund, false) = true
              AND LOWER(COALESCE(p.method, '')) = 'refund'
              AND COALESCE(orig.is_dp, false) = false
              AND COALESCE(orig.paid_at, p.paid_at)::date = %s
        ),
        reopens AS (
            SELECT
                COALESCE(SUM(ABS(COALESCE(p.amount, 0))), 0)::numeric AS reopens
            FROM payments p
            LEFT JOIN payments orig ON orig.id = p.refund_of
            WHERE COALESCE(p.is_refund, false) = true
              AND LOWER(COALESCE(p.method, '')) <> 'refund'
              AND COALESCE(orig.is_dp, false) = false
              AND COALESCE(orig.paid_at, p.paid_at)::date = %s
        )
        SELECT
            (SELECT gross FROM base)
            - (SELECT refunds FROM refunds)
            - (SELECT reopens FROM reopens) AS income
    """
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(query, (target_date, target_date, target_date))
            row = cursor.fetchone()
    if not row:
        return Decimal("0")
    return Decimal(row[0] or 0)


def get_wallet_expenses_for_date(target_date):
    query = """
        SELECT
            wt.tx_id,
            wt.tx_date,
            wt.type,
            wt.amount,
            wt.description,
            w_from.name AS from_wallet_name,
            w_to.name AS to_wallet_name
        FROM office.wallet_transactions wt
        LEFT JOIN office.wallets w_from ON wt.from_wallet_id = w_from.wallet_id
        LEFT JOIN office.wallets w_to ON wt.to_wallet_id = w_to.wallet_id
        LEFT JOIN office.bills b
            ON wt.source_table = 'bills' AND wt.source_id = b.bill_id
        WHERE wt.from_wallet_id IS NOT NULL
          AND wt.type <> 'transfer'
          AND wt.tx_date = %s
          AND NOT (
              wt.type = 'bill_payment'
              AND wt.source_table = 'bills'
              AND b.status = 'cancelled'
          )
        ORDER BY wt.tx_id DESC
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (target_date,))
            rows = cursor.fetchall()
    expenses = []
    for row in rows:
        expenses.append(
            {
                "tx_id": row["tx_id"],
                "tx_date": row["tx_date"],
                "type": row["type"],
                "amount": Decimal(row["amount"] or 0),
                "description": row["description"] or "",
                "from_wallet_name": row["from_wallet_name"] or "-",
                "to_wallet_name": row["to_wallet_name"] or "-",
            }
        )
    return expenses


def get_cashier_expenses_for_date(target_date):
    query = """
        SELECT
            pl.line_id,
            p.date,
            pl.item_name,
            pl.note,
            (pl.qty * pl.price) AS amount,
            COALESCE(u.full_name, u.username) AS created_by,
            CASE
                WHEN COALESCE(pl.note, '') LIKE %s THEN TRUE
                ELSE FALSE
            END AS is_carryover
        FROM office.purchases p
        JOIN office.purchase_lines pl
            ON p.purchase_id = pl.purchase_id
        LEFT JOIN office.users u
            ON u.user_id = COALESCE(pl.created_by_user_id, p.created_by_user_id)
        WHERE p.source = 'cashier'
          AND COALESCE(p.is_draft, FALSE) = FALSE
          AND p.date = %s
        ORDER BY pl.line_id ASC
    """
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, (f"{CARRYOVER_NOTE_PREFIX}%", target_date))
            rows = cursor.fetchall()
    expenses = []
    for row in rows:
        expenses.append(
            {
                "line_id": row["line_id"],
                "date": row["date"],
                "item_name": row["item_name"] or "",
                "note": row["note"] or "",
                "amount": Decimal(row["amount"] or 0),
                "created_by": row["created_by"] or "-",
                "is_carryover": row["is_carryover"],
            }
        )
    return expenses
