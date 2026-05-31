import bcrypt
from dotenv import load_dotenv
import os
import psycopg
from psycopg.errors import UniqueViolation

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")

VALID_ROLES = {"admin", "staff", "user", "cashier"}

def input_user():
    username = input("Enter username: ").strip().lower()
    full_name = input("Enter full name: ").strip()
    password1 = input("Enter password: ").strip()
    password2 = input("Confirm password: ").strip()
    if password1 != password2:
        print("Passwords do not match.")
        return None
    
    password = password1
    role = input("Enter role (admin/staff/user/cashier): ").strip().lower()

    if role not in VALID_ROLES:
        print(f"Invalid role. Choose from {', '.join(VALID_ROLES)}.")
        return None

    password_hash = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    try:
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    INSERT INTO office.users (username, full_name, password_hash, role, created_at)
                    VALUES (%s, %s, %s, %s, NOW())
                """, (username, full_name, password_hash, role))
                conn.commit()
                print(f"User '{username}' with role '{role}' created successfully.")
    except UniqueViolation:
        print("username udah ada")
    except Exception as e:
        print(f"Error creating user: {e}")
        return None
    
if __name__ == "__main__":
    input_user()
