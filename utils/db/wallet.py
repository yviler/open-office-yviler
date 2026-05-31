from utils.db.auth import _conn
from app.models.office.wallets import Wallet
import datetime as dt
from flask_login import current_user
from datetime import date
from decimal import Decimal

def get_active_wallet_list():
    balances = getWalletBalanceByCoalesce()
    wallets = []
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT wallet_id, name, kind, track_balance, is_active, note
                FROM office.wallets
                WHERE is_active = TRUE
                """)
            row = cursor.fetchall()
        for r in row:
            wallets.append({
                "wallet_id":r[0],
                "name":r[1],
                "kind":r[2],
                "track_balance":r[3],
                "is_active":r[4],
                "note":r[5],
                "balance": balances.get(r[0], 0) if r[3] else None,
            })
        return wallets
    
def get_wallet_list():
    balances = getWalletBalanceByCoalesce()
    wallets = []
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT wallet_id, name, kind, track_balance, is_active, note
                FROM office.wallets
                """)
            row = cursor.fetchall()
        for r in row:
            wallets.append({
                "wallet_id":r[0],
                "name":r[1],
                "kind":r[2],
                "track_balance":r[3],
                "is_active":r[4],
                "note":r[5],
                "balance": balances.get(r[0], 0) if r[3] else None,
            })
        return wallets

def getWalletBalanceByCoalesce():
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                            SELECT
                                w.wallet_id,
                                COALESCE(SUM(CASE WHEN tx.to_wallet_id = w.wallet_id THEN tx.amount ELSE 0 END), 0)   AS income,
                                COALESCE(SUM(CASE WHEN tx.from_wallet_id = w.wallet_id THEN tx.amount ELSE 0 END), 0) AS expense
                            FROM office.wallets w
                            LEFT JOIN office.wallet_transactions tx
                                ON tx.to_wallet_id = w.wallet_id OR tx.from_wallet_id = w.wallet_id
                            GROUP BY w.wallet_id;
                            """)
            row = cursor.fetchall()
            balances = {}
            for r in row:
                balance = r[1] - r[2]
                balances[r[0]] = balance
            return balances
        
def create_wallet(name: str, kind: str, track_balance: bool, note: str):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                INSERT INTO office.wallets (name, kind, track_balance, is_active, note)
                VALUES (%s, %s, %s, TRUE, %s)
                """, (name, kind, track_balance, note))
            conn.commit()

def delete_wallet(wallet_id: int):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                DELETE FROM office.wallets
                WHERE wallet_id = %s
                """, (wallet_id,))
            conn.commit()

def toggleWalletActiveStatus(wallet_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE office.wallets
                SET is_active = NOT is_active
                WHERE wallet_id = %s
                RETURNING is_active
            """, (wallet_id,))
            row = cursor.fetchone()
            if row is None:
                raise ValueError(f"wallet_id {wallet_id} not found")
            conn.commit()
            return row[0]

def walletExist(wallet_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 1 FROM office.wallets
                WHERE wallet_id = %s
                """, (wallet_id,))
            row = cursor.fetchone()
            return row is not None
        
def isWalletValid(wallet_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT 1 FROM office.wallets
                WHERE wallet_id = %s AND is_active = TRUE
                """, (wallet_id,))
            row = cursor.fetchone()
            return row is not None
        
def getWalletName(wallet_id: int) -> str:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT name FROM office.wallets
                WHERE wallet_id = %s
                """, (wallet_id,))
            row = cursor.fetchone()
            if row:
                return row[0] or ""
            return None

def trackWalletBalance(wallet_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT track_balance FROM office.wallets
                WHERE wallet_id = %s
                """, (wallet_id,))
            row = cursor.fetchone()
            if row:
                return row[0]
            return False
        
def updateWallet(wallet_id: int, name: str, kind: str, track_balance: bool, note: str, toggle_active: bool):
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                UPDATE office.wallets
                SET name = %s,
                    kind=%s,
                    track_balance=%s,
                    note=%s,
                    is_active = %s
                WHERE wallet_id = %s
                """, (name, kind, track_balance, note, toggle_active, wallet_id))
            conn.commit()    
            
def transferBalanceWalletToWallet(tx_date: date, from_wallet_id: int, to_wallet_id: int, amount: float, note: str):
    with _conn() as conn:
        with conn.cursor() as cursor:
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
                """, (tx_date, from_wallet_id, to_wallet_id, amount, "transfer", note, None, None, dt.datetime.utcnow(), current_user.user_id))
            conn.commit()

def addWalletTransaction(tx_date: date, from_wallet_id: int, to_wallet_id: int, amount: float, tx_type: str, description: str, source_table: str, source_id: int):
    created_by_user_id = getattr(current_user, "user_id", None)
    with _conn() as conn:
        with conn.cursor() as cursor:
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
                """, (tx_date, from_wallet_id, to_wallet_id, amount, tx_type, description, source_table, source_id, dt.datetime.utcnow(), created_by_user_id))
        conn.commit()
      
def getWalletBalance(wallet_id: int) -> float:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                        SELECT
                            COALESCE(SUM(CASE WHEN to_wallet_id = %s THEN amount ELSE 0 END), 0) AS income,
                            COALESCE(SUM(CASE WHEN from_wallet_id = %s THEN amount ELSE 0 END), 0) AS expense
                        FROM office.wallet_transactions
                        """, (wallet_id, wallet_id))
            row = cursor.fetchone()
            if row:
                return row[0] - row[1]
            return 0
    
def getWalletIdByName(name:str) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                    SELECT wallet_id
                    FROM office.wallets
                    WHERE name=%s           
                """, (name,))
            row = cursor.fetchone()
            if  not row:
                return None
            return row[0]
        
def get_wallet(wallet_id: int):
    """
    Ambil 1 dompet beserta saldo (jika dilacak).
    """
    balances = getWalletBalanceByCoalesce()
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT wallet_id, name, kind, track_balance, is_active, note
                FROM office.wallets
                WHERE wallet_id = %s
                """, (wallet_id,))
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "wallet_id": row[0],
                "name": row[1],
                "kind": row[2],
                "track_balance": row[3],
                "is_active": row[4],
                "note": row[5],
                "balance": balances.get(row[0], 0) if row[3] else None,
            }

def getWalletIncome(wallet_id: int) -> float:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT COALESCE(SUM(amount), 0) FROM office.wallet_transactions
                WHERE to_wallet_id = %s
                """, (wallet_id,))
            row = cursor.fetchone() 
            if row:
                return row[0] or 0
            return 0

def getWalletExpense(wallet_id: int) -> float:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT COALESCE(SUM(amount), 0) FROM office.wallet_transactions
                WHERE from_wallet_id =%s
                """, (wallet_id,))
            row = cursor.fetchone()
            if row:
                return row[0] or 0
            return 0

def hasSufficientBalance(wallet_id: int, amount: float) -> bool:
    if(not trackWalletBalance(wallet_id)):
        return True
    if amount <= getWalletBalance(wallet_id):
        return True

    return False
    
def getAllTransactions(start_date: date | None = None, end_date: date | None = None) -> list:
    with _conn() as conn:
        with conn.cursor() as cursor:
            base_query = """
                SELECT wt.tx_id, wt.tx_date, w_from.name AS from_wallet_name, w_to.name AS to_wallet_name, from_wallet_id, to_wallet_id, type, amount, description
                FROM office.wallet_transactions wt
                LEFT JOIN office.wallets w_from ON wt.from_wallet_id = w_from.wallet_id
                LEFT JOIN office.wallets w_to ON wt.to_wallet_id = w_to.wallet_id
            """
            filters = []
            params = []
            if start_date:
                filters.append("wt.tx_date >= %s")
                params.append(start_date)
            if end_date:
                filters.append("wt.tx_date <= %s")
                params.append(end_date)
            if filters:
                base_query += " WHERE " + " AND ".join(filters)
            base_query += " ORDER BY tx_id DESC, tx_date DESC"
            cursor.execute(base_query, tuple(params))
            row = cursor.fetchall()
            transactions = []
            for r in row:
                transactions.append(r)
            return transactions

def getWalletTransactions(wallet_id: int, start_date: date | None = None, end_date: date | None = None) -> list:
    """
    Semua transaksi terkait dompet (masuk/keluar), urut terbaru.
    """
    with _conn() as conn:
        with conn.cursor() as cursor:
            base_query = """
                SELECT
                    wt.tx_id,
                    wt.tx_date,
                    wt.from_wallet_id,
                    wt.to_wallet_id,
                    w_from.name AS from_wallet_name,
                    w_to.name AS to_wallet_name,
                    wt.type,
                    wt.amount,
                    wt.description
                FROM office.wallet_transactions wt
                LEFT JOIN office.wallets w_from ON wt.from_wallet_id = w_from.wallet_id
                LEFT JOIN office.wallets w_to ON wt.to_wallet_id = w_to.wallet_id
                WHERE (wt.from_wallet_id = %s OR wt.to_wallet_id = %s)
            """
            params = [wallet_id, wallet_id]
            if start_date:
                base_query += " AND wt.tx_date >= %s"
                params.append(start_date)
            if end_date:
                base_query += " AND wt.tx_date <= %s"
                params.append(end_date)
            base_query += " ORDER BY wt.tx_id DESC, wt.tx_date DESC"
            cursor.execute(base_query, tuple(params))
            rows = cursor.fetchall()
            transactions = []
            for r in rows:
                direction = "out" if r[2] == wallet_id else "in"
                change = -r[7] if direction == "out" else r[7]
                transactions.append({
                    "tx_id": r[0],
                    "tx_date": r[1],
                    "from_wallet_id": r[2],
                    "to_wallet_id": r[3],
                    "from_wallet_name": r[4],
                    "to_wallet_name": r[5],
                    "type": r[6],
                    "amount": r[7],
                    "description": r[8],
                    "direction": direction,
                    "change": change
                })
            return transactions


def getWalletBalanceBefore(wallet_id: int, start_date: date) -> float:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT
                    COALESCE(SUM(CASE WHEN to_wallet_id = %s THEN amount ELSE 0 END), 0) AS income,
                    COALESCE(SUM(CASE WHEN from_wallet_id = %s THEN amount ELSE 0 END), 0) AS expense
                FROM office.wallet_transactions
                WHERE tx_date < %s
            """, (wallet_id, wallet_id, start_date))
            row = cursor.fetchone()
            if row:
                return row[0] - row[1]
            return 0
