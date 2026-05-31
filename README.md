# open-management

A Flask-based office management portal for tracking employee payroll, vendor bills, market spending, wallets, and approvals — backed by PostgreSQL.

> **Demo / open-source release** — stripped of business-specific config and seeded with generic sample data so you can run it locally in minutes.

---

## Features

- **Employee management** — records, salary history, attendance, leave requests, and loans
- **Payroll** — monthly payroll runs with per-employee deductions and wallet disbursement
- **Vendor management** — vendor catalog, order lines, bills, and payment tracking with credits
- **Wallet ledger** — multiple wallets (cash, bank, virtual), transfers, and balance tracking
- **Market purchasing (Pasar)** — daily market-spend logging with line items and categories
- **Stock tracking** — stock items, POS mappings, and backlog management
- **Budget cycles** — define spend periods with budgets and carryover
- **Approval workflow** — staff-submitted changes queued for admin review
- **Admin reports** — cashflow summary, vendor spend, payroll history
- **Role-based access** — `admin`, `staff`, `viewer`, `cashier` roles

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.10+, Flask 3, Flask-Login |
| Database | PostgreSQL 15+ |
| ORM | SQLAlchemy (via Flask-SQLAlchemy) |
| Auth | bcrypt password hashing |
| Frontend | Jinja2 templates, Vanilla JS, CSS |

---

## Quick start (local)

### Prerequisites

- Python 3.10+
- PostgreSQL 15+ running locally
- `pip`

### 1. Clone and set up

```bash
git clone https://github.com/yviler/open-management-yviler.git
cd open-management-yviler
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env — set DATABASE_URL and SECRET_KEY
```

Key variables:

| Variable | Description |
|---|---|
| `DATABASE_URL` | `postgresql://user:pass@localhost:5432/management_db` |
| `SECRET_KEY` | Any long random string |

### 3. Create the database and seed demo data

```bash
createdb management_db
python scripts/demo_seed.py
```

This creates the `office` schema, all tables, demo users, wallets, vendors, and sample employees.

### 4. Run

```bash
python run.py
```

Open [http://localhost:5002](http://localhost:5002) and log in with any demo credential below.

---

## Demo accounts

| Role | Username | Password |
|---|---|---|
| Admin | `admin` | `admin123` |
| Staff | `staff` | `staff123` |

---

## Project structure

```
open-management-yviler/
├── app/                        # Flask application factory + blueprints
│   ├── __init__.py             # create_app(), db, login_manager
│   ├── config.py               # Config classes (reads from env)
│   ├── models/office/          # SQLAlchemy models (one file per domain)
│   │   ├── users.py            # OfficeUser
│   │   ├── employees.py        # Employee, salary, attendance, loans, payroll
│   │   ├── vendors.py          # Vendor, Bill, BillPayment, VendorCredit
│   │   ├── wallets.py          # Wallet, WalletTransaction
│   │   ├── purchases.py        # Purchase, PurchaseLine, Item, Category
│   │   ├── budgets.py          # BudgetCycle, BudgetAdjustment
│   │   └── approvals.py        # ApprovalRequest
│   └── views/                  # Route blueprints
│       ├── auth.py             # Login / logout
│       ├── office/             # Staff-facing views
│       └── admin/              # Admin-only views
├── utils/                      # Business logic and DB helpers
│   ├── db/                     # Direct psycopg query helpers
│   ├── vendor_orders.py        # Vendor order utilities
│   ├── vendor_payment_utils.py # Payment/credit calculations
│   ├── bill_refunds.py         # Bill reimbursement logic
│   ├── leave_utils.py          # Leave balance calculations
│   └── pasar_legacy.py         # Market-day aggregation helpers
├── templates/                  # Jinja2 HTML templates
│   ├── base.html               # Shared layout
│   ├── login.html
│   ├── office/                 # Staff views
│   └── admin/                  # Admin views
├── static/
│   ├── js/                     # Vanilla JS (per page)
│   └── css/                    # Stylesheets (per page)
├── scripts/
│   ├── demo_seed.py            # Seeds DB with demo data
│   └── create_user.py          # CLI tool to create a user
├── tests/                      # Pytest test suite
├── requirements.txt
└── run.py                      # Dev entrypoint (port 5002)
```

---

## Creating users manually

```bash
python scripts/create_user.py
```

Prompts for username, full name, role, and password.

---

## License

© 2026 [yviler](https://github.com/yviler) — released under the [PolyForm Noncommercial License 1.0](LICENSE).

**Free to use** for personal projects, education, research, and non-commercial organisations.  
**Commercial use requires a separate license** — open an issue or reach out.

If you use this in a project, a credit or star is appreciated.
