from decimal import Decimal

from psycopg.rows import dict_row

from .auth import _conn

_ZERO = Decimal("0")


def payroll_run_exists(period_start, period_end) -> bool:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT 1
                FROM office.payroll_runs
                WHERE period_start = %s AND period_end = %s
                LIMIT 1
                """,
                (period_start, period_end),
            )
            return cursor.fetchone() is not None


def create_payroll_run(period_start, period_end, run_date, description: str | None) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO office.payroll_runs
                    (period_start, period_end, run_date, description)
                VALUES
                    (%s, %s, %s, %s)
                RETURNING payroll_id
                """,
                (period_start, period_end, run_date, description),
            )
            payroll_id = cursor.fetchone()[0]
        conn.commit()
    return payroll_id


def create_payroll_lines(payroll_id: int, wallet_id: int | None) -> int:
    with _conn() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                WITH run_ctx AS (
                    SELECT period_start
                    FROM office.payroll_runs
                    WHERE payroll_id = %s
                )
                INSERT INTO office.payroll_lines
                    (payroll_id, employee_id, base_salary, bonus, deductions, loan_deduction,
                     final_amount, wallet_id)
                SELECT
                    %s AS payroll_id,
                    e.employee_id,
                    (ps.base_pay + e.raise_amount) AS base_salary,
                    0 AS bonus,
                    0 AS deductions,
                    LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(ld.loan_deduction, 0)),
                        COALESCE(ld.remaining_balance, 0)
                    ) AS loan_deduction,
                    (ps.base_pay + e.raise_amount) - LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(ld.loan_deduction, 0)),
                        COALESCE(ld.remaining_balance, 0)
                    ) AS final_amount,
                    %s AS wallet_id
                FROM office.employees e
                CROSS JOIN (
                    SELECT COALESCE(
                        (SELECT base_pay FROM office.employee_pay_settings WHERE settings_id = 1),
                        0
                    ) AS base_pay
                ) ps
                LEFT JOIN (
                    SELECT
                        l.employee_id,
                        COALESCE(SUM(GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)), 0) AS remaining_balance,
                        COALESCE(SUM(
                            LEAST(
                                COALESCE(l.monthly_deduction, 0),
                                GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)
                            )
                        ), 0) AS loan_deduction
                    FROM office.employee_loans l
                    LEFT JOIN (
                        SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                        FROM office.employee_loan_payments
                        GROUP BY loan_id
                    ) paid ON paid.loan_id = l.loan_id
                    WHERE l.status = 'active'
                    GROUP BY l.employee_id
                ) ld ON ld.employee_id = e.employee_id
                LEFT JOIN office.employee_attendance_monthly a
                    ON a.employee_id = e.employee_id
                    AND a.period_start = (SELECT period_start FROM run_ctx)
                WHERE e.is_active = TRUE
                """,
                (payroll_id, payroll_id, wallet_id),
            )
            inserted = cursor.rowcount
        conn.commit()
    return inserted


def apply_payroll_loan_payments(payroll_id: int, payment_date, wallet_id: int | None) -> int:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT employee_id, COALESCE(loan_deduction, 0) AS loan_deduction
                FROM office.payroll_lines
                WHERE payroll_id = %s
                  AND COALESCE(loan_deduction, 0) > 0
                ORDER BY employee_id
                """,
                (payroll_id,),
            )
            payroll_lines = cursor.fetchall()

            if not payroll_lines:
                return 0

            employee_ids = [row["employee_id"] for row in payroll_lines]
            cursor.execute(
                """
                SELECT
                    l.loan_id,
                    l.employee_id,
                    l.created_date,
                    GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0) AS remaining_balance
                FROM office.employee_loans l
                LEFT JOIN (
                    SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                    FROM office.employee_loan_payments
                    GROUP BY loan_id
                ) paid
                    ON paid.loan_id = l.loan_id
                WHERE l.status = 'active'
                  AND l.employee_id = ANY(%s)
                  AND GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0) > 0
                ORDER BY l.employee_id, l.created_date, l.loan_id
                """,
                (employee_ids,),
            )
            loan_rows = cursor.fetchall()

            loans_by_employee: dict[int, list[dict]] = {}
            for loan in loan_rows:
                loans_by_employee.setdefault(loan["employee_id"], []).append(loan)

            inserts: list[tuple] = []
            for line in payroll_lines:
                remaining_to_allocate = line["loan_deduction"] or _ZERO
                if remaining_to_allocate <= _ZERO:
                    continue
                for loan in loans_by_employee.get(line["employee_id"], []):
                    if remaining_to_allocate <= _ZERO:
                        break
                    remaining_balance = loan["remaining_balance"] or _ZERO
                    if remaining_balance <= _ZERO:
                        continue
                    pay_amount = min(remaining_to_allocate, remaining_balance)
                    if pay_amount <= _ZERO:
                        continue
                    inserts.append(
                        (
                            loan["loan_id"],
                            payment_date,
                            pay_amount,
                            True,
                            wallet_id,
                            f"Payroll {payroll_id}",
                        )
                    )
                    remaining_to_allocate -= pay_amount

            if inserts:
                cursor.executemany(
                    """
                    INSERT INTO office.employee_loan_payments
                        (loan_id, payment_date, amount, via_salary, wallet_id, note)
                    VALUES
                        (%s, %s, %s, %s, %s, %s)
                    """,
                    inserts,
                )

            cursor.execute(
                """
                WITH balances AS (
                    SELECT
                        l.loan_id,
                        l.principal,
                        COALESCE(SUM(p.amount), 0) AS paid
                    FROM office.employee_loans l
                    LEFT JOIN office.employee_loan_payments p
                        ON p.loan_id = l.loan_id
                    WHERE l.status = 'active'
                    GROUP BY l.loan_id
                )
                UPDATE office.employee_loans l
                SET status = 'closed'
                FROM balances b
                WHERE l.loan_id = b.loan_id
                  AND l.status = 'active'
                  AND (b.principal - b.paid) <= 0
                """
            )
        conn.commit()
    return len(inserts)


def get_payroll_runs() -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    pr.payroll_id,
                    pr.period_start,
                    pr.period_end,
                    pr.run_date,
                    pr.description,
                    COALESCE(pl.employee_count, 0) AS employee_count,
                    COALESCE(pl.total_paid, 0) AS total_paid
                FROM office.payroll_runs pr
                LEFT JOIN LATERAL (
                    SELECT
                        COUNT(*) AS employee_count,
                        COALESCE(SUM(final_amount), 0) AS total_paid
                    FROM office.payroll_lines
                    WHERE payroll_id = pr.payroll_id
                ) pl ON TRUE
                ORDER BY pr.run_date DESC, pr.payroll_id DESC
                """
            )
            return cursor.fetchall()


def get_payroll_run(payroll_id: int) -> dict | None:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT payroll_id, period_start, period_end, run_date, description
                FROM office.payroll_runs
                WHERE payroll_id = %s
                """,
                (payroll_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None


def get_payroll_lines(payroll_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    pl.payroll_line_id,
                    pl.employee_id,
                    e.full_name,
                    e.role,
                    e.bank_name,
                    e.bank_account_no,
                    pl.base_salary,
                    pl.bonus,
                    (pl.base_salary + pl.bonus) AS gross_salary,
                    pl.deductions,
                    pl.loan_deduction,
                    (pl.deductions + pl.loan_deduction) AS total_deduction,
                    pl.final_amount,
                    w.name AS wallet_name,
                    w.kind AS wallet_kind,
                    a.present_count,
                    a.cuti_count,
                    a.izin_count,
                    a.sick_count,
                    a.absent_count
                FROM office.payroll_lines pl
                INNER JOIN office.payroll_runs pr
                    ON pr.payroll_id = pl.payroll_id
                INNER JOIN office.employees e
                    ON e.employee_id = pl.employee_id
                LEFT JOIN office.wallets w
                    ON w.wallet_id = pl.wallet_id
                LEFT JOIN office.employee_attendance_monthly a
                    ON a.employee_id = pl.employee_id
                    AND a.period_start = pr.period_start
                WHERE pl.payroll_id = %s
                ORDER BY e.full_name
                """,
                (payroll_id,),
            )
            return cursor.fetchall()


def get_payroll_totals(payroll_id: int) -> dict:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    COALESCE(SUM(pl.base_salary + pl.bonus), 0) AS total_salary,
                    COALESCE(SUM(pl.deductions + pl.loan_deduction), 0) AS total_deductions,
                    COALESCE(SUM(pl.final_amount), 0) AS total_paid
                FROM office.payroll_lines pl
                WHERE pl.payroll_id = %s
                """,
                (payroll_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else {
                "total_salary": 0,
                "total_deductions": 0,
                "total_paid": 0,
            }


def get_payroll_summary_by_method(payroll_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    w.name AS wallet_name,
                    w.kind AS wallet_kind,
                    COUNT(*) AS people_count,
                    COALESCE(SUM(pl.final_amount), 0) AS total_paid
                FROM office.payroll_lines pl
                LEFT JOIN office.wallets w
                    ON w.wallet_id = pl.wallet_id
                WHERE pl.payroll_id = %s
                GROUP BY w.name, w.kind
                ORDER BY total_paid DESC, w.name
                """,
                (payroll_id,),
            )
            return cursor.fetchall()


def get_payroll_summary_by_bank(payroll_id: int) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    COALESCE(e.bank_name, '-') AS bank_name,
                    COUNT(*) AS people_count,
                    COALESCE(SUM(pl.final_amount), 0) AS total_paid
                FROM office.payroll_lines pl
                INNER JOIN office.employees e
                    ON e.employee_id = pl.employee_id
                WHERE pl.payroll_id = %s
                GROUP BY COALESCE(e.bank_name, '-')
                ORDER BY total_paid DESC, bank_name
                """,
                (payroll_id,),
            )
            return cursor.fetchall()


def get_payroll_preview_lines(period_start, wallet_id: int | None) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    e.employee_id,
                    e.full_name,
                    e.role,
                    e.bank_name,
                    e.bank_account_no,
                    (ps.base_pay + COALESCE(e.raise_amount, 0)) AS base_salary,
                    0 AS bonus,
                    (ps.base_pay + COALESCE(e.raise_amount, 0)) AS gross_salary,
                    0 AS deductions,
                    LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(ld.loan_deduction, 0)),
                        COALESCE(ld.remaining_balance, 0)
                    ) AS loan_deduction,
                    LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(ld.loan_deduction, 0)),
                        COALESCE(ld.remaining_balance, 0)
                    ) AS total_deduction,
                    (ps.base_pay + COALESCE(e.raise_amount, 0)) - LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(ld.loan_deduction, 0)),
                        COALESCE(ld.remaining_balance, 0)
                    ) AS final_amount,
                    w.name AS wallet_name,
                    w.kind AS wallet_kind,
                    a.present_count,
                    a.cuti_count,
                    a.izin_count,
                    a.sick_count,
                    a.absent_count
                FROM office.employees e
                CROSS JOIN (
                    SELECT COALESCE(
                        (SELECT base_pay FROM office.employee_pay_settings WHERE settings_id = 1),
                        0
                    ) AS base_pay
                ) ps
                LEFT JOIN (
                    SELECT
                        l.employee_id,
                        COALESCE(SUM(GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)), 0) AS remaining_balance,
                        COALESCE(SUM(
                            LEAST(
                                COALESCE(l.monthly_deduction, 0),
                                GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)
                            )
                        ), 0) AS loan_deduction
                    FROM office.employee_loans l
                    LEFT JOIN (
                        SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                        FROM office.employee_loan_payments
                        GROUP BY loan_id
                    ) paid ON paid.loan_id = l.loan_id
                    WHERE l.status = 'active'
                    GROUP BY l.employee_id
                ) ld ON ld.employee_id = e.employee_id
                LEFT JOIN office.wallets w
                    ON w.wallet_id = %s
                LEFT JOIN office.employee_attendance_monthly a
                    ON a.employee_id = e.employee_id
                    AND a.period_start = %s
                WHERE e.is_active = TRUE
                ORDER BY e.full_name
                """,
                (wallet_id, period_start),
            )
            return cursor.fetchall()


def get_payroll_preview_loan_issues(period_start) -> list[dict]:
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
                    COALESCE(l.monthly_deduction, 0) AS default_monthly_deduction,
                    LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(l.monthly_deduction, 0)),
                        GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)
                    ) AS monthly_deduction
                FROM office.employee_loans l
                INNER JOIN office.employees e
                    ON e.employee_id = l.employee_id
                LEFT JOIN (
                    SELECT loan_id, COALESCE(SUM(amount), 0) AS paid_total
                    FROM office.employee_loan_payments
                    GROUP BY loan_id
                ) paid
                    ON paid.loan_id = l.loan_id
                LEFT JOIN office.employee_attendance_monthly a
                    ON a.employee_id = l.employee_id
                    AND a.period_start = %s
                WHERE e.is_active = TRUE
                  AND l.status = 'active'
                  AND GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0) > 0
                  AND LEAST(
                        COALESCE(a.loan_deduction_override, COALESCE(l.monthly_deduction, 0)),
                        GREATEST(l.principal - COALESCE(paid.paid_total, 0), 0)
                  ) <= 0
                ORDER BY e.full_name, l.created_date DESC, l.loan_id DESC
                """,
                (period_start,),
            )
            return cursor.fetchall()
