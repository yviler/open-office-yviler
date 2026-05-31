"""
Seed the database with demo data.

Usage:
    python scripts/demo_seed.py [--if-empty]

    --if-empty  Only seed if the users table is empty (safe to run in production).

Creates the `office` schema and all tables, then inserts demo users, wallets,
categories, vendors, employees, and a sample budget cycle.
"""

import argparse
import datetime as dt
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import bcrypt
import psycopg

from app import create_app, db
from app.config import Config
from app.models.office import (
    BudgetCycle,
    Category,
    Employee,
    EmployeeSalaryHistory,
    Item,
    OfficeUser,
    Vendor,
    VendorItem,
    Wallet,
)


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _ensure_schema(database_url: str) -> None:
    with psycopg.connect(database_url) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS office")
        conn.commit()


def seed(if_empty: bool = False) -> None:
    app = create_app()
    with app.app_context():
        _ensure_schema(Config.DATABASE_URL)
        db.create_all()

        if if_empty and db.session.query(OfficeUser).count() > 0:
            print("[skip] Database already has users — skipping seed.")
            return

        # ── Users ────────────────────────────────────────────────────────────
        admin = OfficeUser(
            username="admin",
            full_name="Demo Admin",
            role="admin",
            password_hash=_hash("admin123"),
        )
        staff = OfficeUser(
            username="staff",
            full_name="Demo Staff",
            role="staff",
            password_hash=_hash("staff123"),
        )
        db.session.add_all([admin, staff])
        db.session.flush()

        # ── Wallets ──────────────────────────────────────────────────────────
        cash_wallet = Wallet(name="Office Cash", kind="cash", track_balance=True)
        bank_wallet = Wallet(name="Bank Account", kind="bank", track_balance=True)
        petty_cash = Wallet(name="Petty Cash", kind="cash", track_balance=True)
        db.session.add_all([cash_wallet, bank_wallet, petty_cash])

        # ── Categories ───────────────────────────────────────────────────────
        categories = [
            Category(name="Groceries", scope="pasar"),
            Category(name="Produce", scope="pasar"),
            Category(name="Cleaning Supplies", scope="bill"),
            Category(name="Office Supplies", scope="bill"),
            Category(name="Utilities", scope="bill"),
            Category(name="Salary", scope="employee"),
        ]
        db.session.add_all(categories)

        # ── Items (market / pasar) ────────────────────────────────────────────
        items = [
            Item(name="Rice", unit_default="kg"),
            Item(name="Sugar", unit_default="kg"),
            Item(name="Cooking Oil", unit_default="liter"),
            Item(name="Salt", unit_default="pack"),
            Item(name="Tomatoes", unit_default="kg"),
            Item(name="Onion", unit_default="kg"),
            Item(name="Chicken", unit_default="kg"),
            Item(name="Eggs", unit_default="tray"),
        ]
        db.session.add_all(items)
        db.session.flush()

        # ── Vendors ──────────────────────────────────────────────────────────
        vendor_a = Vendor(
            name="ABC Supplies Co.",
            contact_person="John Doe",
            phone="08123456789",
            note="Main office supply vendor",
        )
        vendor_b = Vendor(
            name="XYZ Cleaning Services",
            contact_person="Jane Smith",
            phone="08234567890",
            note="Monthly cleaning service",
        )
        vendor_c = Vendor(
            name="Fresh Market",
            contact_person="Ali",
            phone="08345678901",
            note="Daily produce supplier",
        )
        db.session.add_all([vendor_a, vendor_b, vendor_c])
        db.session.flush()

        vendor_items = [
            VendorItem(vendor=vendor_a, item_name="A4 Paper (ream)", default_price=45000),
            VendorItem(vendor_a, item_name="Ballpoint Pen (box)", default_price=25000),
            VendorItem(vendor=vendor_b, item_name="Monthly Cleaning", default_price=500000),
            VendorItem(vendor=vendor_c, item=items[0], item_name="Rice", default_price=14000),
            VendorItem(vendor=vendor_c, item=items[6], item_name="Chicken", default_price=38000),
        ]
        db.session.add_all(vendor_items)

        # ── Employees ────────────────────────────────────────────────────────
        today = dt.date.today()
        employees_data = [
            ("Alice Johnson", "alice", "Cook", dt.date(2023, 3, 1), 3_500_000),
            ("Bob Williams", "bob", "Cleaner", dt.date(2022, 6, 15), 2_800_000),
            ("Carol Davis", "carol", "Admin", dt.date(2021, 1, 10), 4_200_000),
            ("David Lee", "dave", "Security", dt.date(2023, 9, 5), 3_000_000),
        ]
        for full_name, nickname, role, join_date, salary in employees_data:
            emp = Employee(
                full_name=full_name,
                nickname=nickname,
                role=role,
                join_date=join_date,
                is_active=True,
            )
            db.session.add(emp)
            db.session.flush()
            db.session.add(
                EmployeeSalaryHistory(
                    employee=emp,
                    start_date=join_date,
                    amount=salary,
                )
            )

        # ── Budget cycle ─────────────────────────────────────────────────────
        month_start = today.replace(day=1)
        next_month = (month_start + dt.timedelta(days=32)).replace(day=1)
        cycle = BudgetCycle(
            start_date=month_start,
            end_date=next_month - dt.timedelta(days=1),
            budget_amount=5_000_000,
            opening_carryover=0,
            note="Demo monthly cycle",
        )
        db.session.add(cycle)

        db.session.commit()
        print("[✓] Demo data seeded successfully.")
        print()
        print("  Demo accounts:")
        print("    admin   / admin123  (role: admin)")
        print("    staff   / staff123  (role: staff)")
        print()
        print("  Visit: http://localhost:5002")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Only seed if the users table is empty",
    )
    args = parser.parse_args()
    seed(if_empty=args.if_empty)
