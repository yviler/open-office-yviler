import psycopg
import bcrypt
from app.config import Config

def _conn():
    return psycopg.connect(Config.DATABASE_URL)

def authenticate(username: str, password: str):
    """Authenticate a user by username and password.

    Args:
        username (str): The username of the user.
        password (str): The password of the user.
    Returns:
        User object if authentication is successful, None otherwise.
    """
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT user_id, username, password_hash, role, is_active
                FROM office.users
                WHERE username = %s 
                LIMIT 1
                """, (username,))
            row = cursor.fetchone()
            if row:
                username = row[1]
                password_hash = row[2]
                if bcrypt.checkpw(password.encode('utf-8'), password_hash.encode('utf-8')):
                    from app.models.office.users import OfficeUser
                    return OfficeUser(user_id=row[0], username=username, role=row[3], is_active=row[4])
                else:
                    return None 
            else: 
                return None
