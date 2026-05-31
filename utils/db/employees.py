from datetime import date
import json

from psycopg.rows import dict_row

from .auth import _conn


def get_employee_list(include_inactive: bool = True) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            query = """
                SELECT employee_id, full_name, nickname, role, join_date, is_active, national_id
                FROM office.employees
            """
            params = []
            if not include_inactive:
                query += " WHERE is_active = TRUE"
            query += " ORDER BY full_name"
            cursor.execute(query, params)
            return cursor.fetchall()


def get_employee_by_id(employee_id: int) -> dict | None:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    employee_id,
                    full_name,
                    nickname,
                    role,
                    join_date,
                    leave_date,
                    is_active,
                    national_id,
                    bank_name,
                    bank_account_no,
                    note,
                    raise_amount
                FROM office.employees
                WHERE employee_id = %s
                """,
                (employee_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None


def get_employee_list_admin(include_inactive: bool = True) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            query = """
                SELECT
                    e.employee_id,
                    e.full_name,
                    e.nickname,
                    e.role,
                    e.join_date,
                    e.is_active,
                    e.national_id,
                    e.bank_name,
                    e.bank_account_no,
                    e.raise_amount,
                    COALESCE(ps.base_pay, 0) AS base_pay,
                    COALESCE(ps.base_pay, 0) + e.raise_amount AS total_pay
                FROM office.employees e
                LEFT JOIN office.employee_pay_settings ps
                    ON ps.settings_id = 1
            """
            params = []
            if not include_inactive:
                query += " WHERE e.is_active = TRUE"
            query += " ORDER BY e.full_name"
            cursor.execute(query, params)
            return cursor.fetchall()


def get_employee_summary() -> dict:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM office.employees WHERE is_active = TRUE"
            )
            active_employees = cursor.fetchone()[0] or 0

            cursor.execute(
                "SELECT COUNT(*) FROM office.employee_loans WHERE status = 'active'"
            )
            active_loans = cursor.fetchone()[0] or 0

            cursor.execute(
                """
                SELECT payroll_id, run_date
                FROM office.payroll_runs
                ORDER BY run_date DESC
                LIMIT 1
                """
            )
            row = cursor.fetchone()
            latest_payroll = None
            if row:
                latest_payroll = {"payroll_id": row[0], "run_date": row[1]}

    return {
        "active_employees": active_employees,
        "active_loans": active_loans,
        "latest_payroll": latest_payroll,
    }


def employee_name_exists(full_name: str, employee_id: int | None = None) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            query = """
                SELECT 1
                FROM office.employees
                WHERE lower(full_name) = lower(%s)
            """
            params = [full_name]
            if employee_id is not None:
                query += " AND employee_id <> %s"
                params.append(employee_id)
            query += " LIMIT 1"
            cursor.execute(query, tuple(params))
            return cursor.fetchone() is not None


def add_employee(
    *,
    full_name: str,
    nickname: str | None,
    role: str | None,
    join_date: date | None,
    is_active: bool,
    national_id: str | None,
    bank_name: str | None,
    bank_account_no: str | None,
    note: str | None,
) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employees
                    (full_name, nickname, role, join_date, is_active, national_id, bank_name, bank_account_no, note)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING employee_id
                """,
                (
                    full_name,
                    nickname,
                    role,
                    join_date,
                    is_active,
                    national_id,
                    bank_name,
                    bank_account_no,
                    note,
                ),
            )
            employee_id = cursor.fetchone()[0]
        conn.commit()
    return employee_id


def get_employee_pay_settings() -> dict:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT base_pay, updated_at
                FROM office.employee_pay_settings
                WHERE settings_id = 1
                """
            )
            row = cursor.fetchone()
    if row:
        return row
    return {"base_pay": 0, "updated_at": None}


def set_employee_base_pay(base_pay) -> None:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_pay_settings (settings_id, base_pay, updated_at)
                VALUES (1, %s, now())
                ON CONFLICT (settings_id) DO UPDATE
                SET base_pay = EXCLUDED.base_pay,
                    updated_at = now()
                """,
                (base_pay,),
            )
        conn.commit()


def update_employee_raise(
    employee_id: int, raise_amount, changed_by_user_id: int | None
) -> bool:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT raise_amount
                FROM office.employees
                WHERE employee_id = %s
                """,
                (employee_id,),
            )
            row = cursor.fetchone()
            if not row:
                return False
            current_raise = row["raise_amount"] or 0
            if current_raise == raise_amount:
                return True

            cursor.execute(
                """
                UPDATE office.employees
                SET raise_amount = %s
                WHERE employee_id = %s
                """,
                (raise_amount, employee_id),
            )
            cursor.execute(
                """
                INSERT INTO office.employee_raise_history
                    (employee_id, raise_amount, created_by_user_id)
                VALUES
                    (%s, %s, %s)
                """,
                (employee_id, raise_amount, changed_by_user_id),
            )
        conn.commit()
    return True


def update_employee_raises_bulk(
    raise_updates: list[tuple[int, object]],
    changed_by_user_id: int | None,
) -> dict:
    if not raise_updates:
        return {
            "updated_count": 0,
            "unchanged_count": 0,
            "missing_ids": [],
        }

    employee_ids = [employee_id for employee_id, _amount in raise_updates]
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT employee_id, raise_amount
                FROM office.employees
                WHERE employee_id = ANY(%s)
                """,
                (employee_ids,),
            )
            current_rows = {
                row["employee_id"]: row["raise_amount"] or 0
                for row in cursor.fetchall()
            }

            updated_count = 0
            unchanged_count = 0
            missing_ids: list[int] = []

            for employee_id, raise_amount in raise_updates:
                if employee_id not in current_rows:
                    missing_ids.append(employee_id)
                    continue

                current_raise = current_rows[employee_id]
                if current_raise == raise_amount:
                    unchanged_count += 1
                    continue

                cursor.execute(
                    """
                    UPDATE office.employees
                    SET raise_amount = %s
                    WHERE employee_id = %s
                    """,
                    (raise_amount, employee_id),
                )
                cursor.execute(
                    """
                    INSERT INTO office.employee_raise_history
                        (employee_id, raise_amount, created_by_user_id)
                    VALUES
                        (%s, %s, %s)
                    """,
                    (employee_id, raise_amount, changed_by_user_id),
                )
                updated_count += 1
        conn.commit()

    return {
        "updated_count": updated_count,
        "unchanged_count": unchanged_count,
        "missing_ids": missing_ids,
    }


def get_employee_raise_history(employee_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    h.raise_id,
                    h.raise_amount,
                    h.note,
                    h.created_at,
                    u.full_name AS created_by_name,
                    u.username AS created_by_username
                FROM office.employee_raise_history h
                LEFT JOIN office.users u
                    ON u.user_id = h.created_by_user_id
                WHERE h.employee_id = %s
                ORDER BY h.created_at DESC, h.raise_id DESC
                """,
                (employee_id,),
            )
            return cursor.fetchall()


def update_employee_profile(
    *,
    employee_id: int,
    full_name: str,
    nickname: str | None,
    role: str | None,
    join_date: date | None,
    leave_date: date | None,
    is_active: bool,
    national_id: str | None,
    bank_name: str | None,
    bank_account_no: str | None,
    note: str | None,
    updated_by_user_id: int | None,
) -> bool:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    full_name,
                    nickname,
                    role,
                    join_date,
                    leave_date,
                    is_active,
                    national_id,
                    bank_name,
                    bank_account_no,
                    note
                FROM office.employees
                WHERE employee_id = %s
                """,
                (employee_id,),
            )
            current = cursor.fetchone()
            if not current:
                return False
            current = dict(current)

            new_data = {
                "full_name": full_name,
                "nickname": nickname,
                "role": role,
                "join_date": join_date,
                "leave_date": leave_date,
                "is_active": is_active,
                "national_id": national_id,
                "bank_name": bank_name,
                "bank_account_no": bank_account_no,
                "note": note,
            }

            old_changes = {}
            new_changes = {}
            for key, value in new_data.items():
                if current.get(key) != value:
                    old_changes[key] = current.get(key)
                    new_changes[key] = value

            if not new_changes:
                return True

            cursor.execute(
                """
                UPDATE office.employees
                SET
                    full_name = %s,
                    nickname = %s,
                    role = %s,
                    join_date = %s,
                    leave_date = %s,
                    is_active = %s,
                    national_id = %s,
                    bank_name = %s,
                    bank_account_no = %s,
                    note = %s
                WHERE employee_id = %s
                """,
                (
                    full_name,
                    nickname,
                    role,
                    join_date,
                    leave_date,
                    is_active,
                    national_id,
                    bank_name,
                    bank_account_no,
                    note,
                    employee_id,
                ),
            )

            cursor.execute(
                """
                INSERT INTO office.employee_audit_log
                    (employee_id, action, old_data, new_data, changed_by_user_id)
                VALUES
                    (%s, %s, %s::jsonb, %s::jsonb, %s)
                """,
                (
                    employee_id,
                    "update",
                    json.dumps(old_changes, default=str),
                    json.dumps(new_changes, default=str),
                    updated_by_user_id,
                ),
            )
        conn.commit()
    return True


def get_employee_audit_log(employee_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    log_id,
                    action,
                    old_data::text AS old_data,
                    new_data::text AS new_data,
                    changed_at,
                    u.full_name AS changed_by_name,
                    u.username AS changed_by_username
                FROM office.employee_audit_log
                LEFT JOIN office.users u
                    ON u.user_id = office.employee_audit_log.changed_by_user_id
                WHERE employee_id = %s
                ORDER BY changed_at DESC, log_id DESC
                """,
                (employee_id,),
            )
            return cursor.fetchall()


def get_employee_loans() -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    l.loan_id,
                    l.employee_id,
                    e.full_name,
                    l.created_date,
                    l.principal,
                    COALESCE(paid.paid_total, 0) AS paid_total,
                    GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0) AS remaining_balance,
                    l.reason,
                    l.status,
                    l.monthly_deduction,
                    l.note
                FROM office.employee_loans l
                INNER JOIN office.employees e
                    ON e.employee_id = l.employee_id
                LEFT JOIN (
                    SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                    FROM office.employee_loan_payments
                    GROUP BY loan_id
                ) paid
                    ON paid.loan_id = l.loan_id
                ORDER BY l.created_date DESC, l.loan_id DESC
                """
            )
            return cursor.fetchall()


def get_employee_loan_summary() -> dict:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT COALESCE(SUM(GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)), 0)
                FROM office.employee_loans l
                LEFT JOIN (
                    SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                    FROM office.employee_loan_payments
                    GROUP BY loan_id
                ) paid
                    ON paid.loan_id = l.loan_id
                WHERE l.status = 'active'
                """
            )
            active_debt = cursor.fetchone()[0] or 0
            cursor.execute(
                "SELECT COUNT(*) FROM office.employee_loans WHERE status = 'active'"
            )
            active_count = cursor.fetchone()[0] or 0
            cursor.execute(
                "SELECT COUNT(*) FROM office.employee_loans WHERE status = 'pending'"
            )
            pending_count = cursor.fetchone()[0] or 0
    return {
        "active_debt": active_debt,
        "active_count": active_count,
        "pending_count": pending_count,
    }


def add_employee_loan_request(
    *,
    employee_id: int,
    created_date: date,
    principal,
    reason: str | None,
    monthly_deduction,
    note: str | None,
) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_loans
                    (employee_id, created_date, principal, reason, status, monthly_deduction, note)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s)
                RETURNING loan_id
                """,
                (
                    employee_id,
                    created_date,
                    principal,
                    reason,
                    "pending",
                    monthly_deduction,
                    note,
                ),
            )
            loan_id = cursor.fetchone()[0]
        conn.commit()
    return loan_id


def approve_employee_loan(loan_id: int) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.employee_loans
                SET status = 'active'
                WHERE loan_id = %s AND status = 'pending'
                """,
                (loan_id,),
            )
            updated = cursor.rowcount > 0
        conn.commit()
    return updated


def update_employee_loan_monthly(loan_id: int, monthly_deduction) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.employee_loans
                SET monthly_deduction = %s
                WHERE loan_id = %s
                """,
                (monthly_deduction, loan_id),
            )
            updated = cursor.rowcount > 0
        conn.commit()
    return updated


def get_employee_attendance_monthly(period_start: date) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    e.employee_id,
                    e.full_name,
                    e.nickname,
                    e.role,
                    a.attendance_id,
                    a.present_count,
                    a.cuti_count,
                    a.izin_count,
                    a.sick_count,
                    a.absent_count,
                    a.note,
                    a.loan_deduction_override,
                    COALESCE(ls.loan_remaining_balance, 0) AS loan_remaining_balance,
                    COALESCE(ls.default_monthly_deduction, 0) AS default_loan_deduction,
                    LEAST(
                        COALESCE(
                            a.loan_deduction_override,
                            COALESCE(ls.default_monthly_deduction, 0)
                        ),
                        COALESCE(ls.loan_remaining_balance, 0)
                    ) AS effective_loan_deduction
                FROM office.employees e
                LEFT JOIN office.employee_attendance_monthly a
                    ON a.employee_id = e.employee_id
                    AND a.period_start = %s
                LEFT JOIN (
                    SELECT
                        l.employee_id,
                        COALESCE(SUM(GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)), 0) AS loan_remaining_balance,
                        COALESCE(SUM(
                            LEAST(
                                COALESCE(l.monthly_deduction, 0),
                                GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)
                            )
                        ), 0) AS default_monthly_deduction
                    FROM office.employee_loans l
                    LEFT JOIN (
                        SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                        FROM office.employee_loan_payments
                        GROUP BY loan_id
                    ) paid ON paid.loan_id = l.loan_id
                    WHERE l.status = 'active'
                    GROUP BY l.employee_id
                ) ls ON ls.employee_id = e.employee_id
                WHERE e.is_active = TRUE
                ORDER BY e.full_name
                """,
                (period_start,),
            )
            return cursor.fetchall()


def ensure_employee_attendance_monthly(period_start: date, created_by_user_id: int | None) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_attendance_monthly
                    (employee_id, period_start, created_by_user_id)
                SELECT employee_id, %s, %s
                FROM office.employees
                WHERE is_active = TRUE
                ON CONFLICT (employee_id, period_start) DO NOTHING
                """,
                (period_start, created_by_user_id),
            )
            inserted = cursor.rowcount
        conn.commit()
    return inserted


def upsert_employee_attendance_monthly(
    *,
    employee_id: int,
    period_start: date,
    present_count: int,
    cuti_count: int,
    izin_count: int,
    sick_count: int,
    absent_count: int,
    note: str | None,
    loan_deduction_override=None,
    updated_by_user_id: int | None,
) -> None:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_attendance_monthly
                    (employee_id, period_start, present_count, cuti_count, izin_count,
                     sick_count, absent_count, note, loan_deduction_override, updated_by_user_id)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (employee_id, period_start) DO UPDATE
                SET present_count = EXCLUDED.present_count,
                    cuti_count = EXCLUDED.cuti_count,
                    izin_count = EXCLUDED.izin_count,
                    sick_count = EXCLUDED.sick_count,
                    absent_count = EXCLUDED.absent_count,
                    note = EXCLUDED.note,
                    loan_deduction_override = EXCLUDED.loan_deduction_override,
                    updated_at = now(),
                    updated_by_user_id = EXCLUDED.updated_by_user_id
                """,
                (
                    employee_id,
                    period_start,
                    present_count,
                    cuti_count,
                    izin_count,
                    sick_count,
                    absent_count,
                    note,
                    loan_deduction_override,
                    updated_by_user_id,
                ),
            )
        conn.commit()


def get_attendance_period(period_start: date) -> dict | None:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    period_start,
                    days_in_month,
                    note,
                    status,
                    submitted_at,
                    submitted_by_user_id,
                    updated_at
                FROM office.employee_attendance_periods
                WHERE period_start = %s
                """,
                (period_start,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None


def upsert_attendance_period(
    *, period_start: date, days_in_month: int, note: str | None, updated_by_user_id: int | None
) -> None:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_attendance_periods
                    (period_start, days_in_month, note, created_by_user_id, updated_by_user_id)
                VALUES
                    (%s, %s, %s, %s, %s)
                ON CONFLICT (period_start) DO UPDATE
                SET days_in_month = EXCLUDED.days_in_month,
                    note = EXCLUDED.note,
                    status = CASE
                        WHEN office.employee_attendance_periods.status = 'submitted'
                        THEN office.employee_attendance_periods.status
                        ELSE 'draft'
                    END,
                    updated_at = now(),
                    updated_by_user_id = EXCLUDED.updated_by_user_id
                """,
                (period_start, days_in_month, note, updated_by_user_id, updated_by_user_id),
            )
        conn.commit()


def set_attendance_period_status(
    *,
    period_start: date,
    status: str,
    updated_by_user_id: int | None,
    submitted_by_user_id: int | None = None,
) -> None:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE office.employee_attendance_periods
                SET status = %s,
                    submitted_at = CASE WHEN %s = 'submitted' THEN now() ELSE NULL END,
                    submitted_by_user_id = CASE WHEN %s = 'submitted' THEN %s ELSE NULL END,
                    updated_at = now(),
                    updated_by_user_id = %s
                WHERE period_start = %s
                """,
                (
                    status,
                    status,
                    status,
                    submitted_by_user_id,
                    updated_by_user_id,
                    period_start,
                ),
            )
        conn.commit()


def upsert_employee_attendance_monthly_bulk(
    *,
    period_start: date,
    rows: list[dict],
    updated_by_user_id: int | None,
) -> None:
    if not rows:
        return

    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO office.employee_attendance_monthly
                    (employee_id, period_start, present_count, cuti_count, izin_count,
                     sick_count, absent_count, note, loan_deduction_override, updated_by_user_id)
                VALUES
                    (%(employee_id)s, %(period_start)s, %(present_count)s, %(cuti_count)s, %(izin_count)s,
                     %(sick_count)s, %(absent_count)s, %(note)s, %(loan_deduction_override)s, %(updated_by_user_id)s)
                ON CONFLICT (employee_id, period_start) DO UPDATE
                SET present_count = EXCLUDED.present_count,
                    cuti_count = EXCLUDED.cuti_count,
                    izin_count = EXCLUDED.izin_count,
                    sick_count = EXCLUDED.sick_count,
                    absent_count = EXCLUDED.absent_count,
                    note = EXCLUDED.note,
                    loan_deduction_override = EXCLUDED.loan_deduction_override,
                    updated_at = now(),
                    updated_by_user_id = EXCLUDED.updated_by_user_id
                """,
                [
                    {
                        "employee_id": row["employee_id"],
                        "period_start": period_start,
                        "present_count": row["present_count"],
                        "cuti_count": row["cuti_count"],
                        "izin_count": row["izin_count"],
                        "sick_count": row["sick_count"],
                        "absent_count": row["absent_count"],
                        "note": row.get("note"),
                        "loan_deduction_override": row.get("loan_deduction_override"),
                        "updated_by_user_id": updated_by_user_id,
                    }
                    for row in rows
                ],
            )
        conn.commit()


def get_attendance_month_overview(year: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                WITH months AS (
                    SELECT generate_series(
                        make_date(%s, 1, 1),
                        make_date(%s, 12, 1),
                        interval '1 month'
                    )::date AS period_start
                ),
                attendance_counts AS (
                    SELECT period_start, COUNT(*) AS attendance_count
                    FROM office.employee_attendance_monthly
                    WHERE period_start >= make_date(%s, 1, 1)
                      AND period_start < make_date(%s + 1, 1, 1)
                    GROUP BY period_start
                )
                SELECT
                    m.period_start,
                    p.days_in_month,
                    p.note,
                    p.status,
                    p.submitted_at,
                    p.submitted_by_user_id,
                    COALESCE(a.attendance_count, 0) AS attendance_count
                FROM months m
                LEFT JOIN office.employee_attendance_periods p
                    ON p.period_start = m.period_start
                LEFT JOIN attendance_counts a
                    ON a.period_start = m.period_start
                ORDER BY m.period_start
                """,
                (year, year, year, year),
            )
            return cursor.fetchall()
