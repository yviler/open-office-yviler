from datetime import date
import json

from psycopg.rows import dict_row

from .auth import _conn


def get_leave_types(include_inactive: bool = True) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            query = """
                SELECT leave_type_id, name, is_active, note
                FROM office.leave_types
            """
            params = []
            if not include_inactive:
                query += " WHERE is_active = TRUE"
            query += " ORDER BY name"
            cursor.execute(query, params)
            return cursor.fetchall()


def add_leave_type(name: str, created_by_user_id: int | None) -> int | None:
    clean_name = (name or "").strip()
    if not clean_name:
        return None
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT leave_type_id
                FROM office.leave_types
                WHERE lower(name) = lower(%s)
                """,
                (clean_name,),
            )
            if cursor.fetchone():
                return None
            cursor.execute(
                """
                INSERT INTO office.leave_types (name, created_by_user_id)
                VALUES (%s, %s)
                RETURNING leave_type_id
                """,
                (clean_name, created_by_user_id),
            )
            leave_type_id = cursor.fetchone()["leave_type_id"]
        conn.commit()
    return leave_type_id


def get_leave_requests() -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    lr.leave_id,
                    lr.employee_id,
                    e.full_name,
                    e.role AS employee_role,
                    lr.leave_type_id,
                    lt.name AS leave_type,
                    lr.is_paid,
                    lr.reason,
                    lr.requested_start_date,
                    lr.requested_end_date,
                    lr.requested_start_half,
                    lr.requested_end_half,
                    lr.approved_start_date,
                    lr.approved_end_date,
                    lr.approved_start_half,
                    lr.approved_end_half,
                    lr.status,
                    lr.created_at,
                    lr.updated_at,
                    lr.decided_at,
                    lr.decision_note,
                    cu.full_name AS created_by_name,
                    cu.username AS created_by_username,
                    du.full_name AS decided_by_name,
                    du.username AS decided_by_username
                FROM office.employee_leave_requests lr
                JOIN office.employees e
                    ON e.employee_id = lr.employee_id
                JOIN office.leave_types lt
                    ON lt.leave_type_id = lr.leave_type_id
                LEFT JOIN office.users cu
                    ON cu.user_id = lr.created_by_user_id
                LEFT JOIN office.users du
                    ON du.user_id = lr.decided_by_user_id
                ORDER BY lr.created_at DESC, lr.leave_id DESC
                """
            )
            return cursor.fetchall()


def get_leave_requests_overlapping(start_date: date, end_date: date) -> list[dict]:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    lr.leave_id,
                    lr.employee_id,
                    e.full_name,
                    e.role AS employee_role,
                    lr.leave_type_id,
                    lt.name AS leave_type,
                    lr.is_paid,
                    lr.reason,
                    lr.requested_start_date,
                    lr.requested_end_date,
                    lr.requested_start_half,
                    lr.requested_end_half,
                    lr.approved_start_date,
                    lr.approved_end_date,
                    lr.approved_start_half,
                    lr.approved_end_half,
                    lr.status
                FROM office.employee_leave_requests lr
                JOIN office.employees e
                    ON e.employee_id = lr.employee_id
                JOIN office.leave_types lt
                    ON lt.leave_type_id = lr.leave_type_id
                WHERE lr.status IN ('pending', 'approved')
                  AND (
                        (lr.requested_start_date <= %s AND lr.requested_end_date >= %s)
                     OR (lr.approved_start_date <= %s AND lr.approved_end_date >= %s)
                  )
                ORDER BY lr.leave_id
                """,
                (end_date, start_date, end_date, start_date),
            )
            return cursor.fetchall()


def add_leave_request(
    *,
    employee_id: int,
    leave_type_id: int,
    is_paid: bool,
    reason: str | None,
    requested_start_date: date,
    requested_end_date: date,
    requested_start_half: bool,
    requested_end_half: bool,
    created_by_user_id: int | None,
) -> int:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                INSERT INTO office.employee_leave_requests
                    (
                        employee_id,
                        leave_type_id,
                        is_paid,
                        reason,
                        requested_start_date,
                        requested_end_date,
                        requested_start_half,
                        requested_end_half,
                        created_by_user_id,
                        updated_by_user_id
                    )
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING leave_id
                """,
                (
                    employee_id,
                    leave_type_id,
                    is_paid,
                    reason,
                    requested_start_date,
                    requested_end_date,
                    requested_start_half,
                    requested_end_half,
                    created_by_user_id,
                    created_by_user_id,
                ),
            )
            leave_id = cursor.fetchone()["leave_id"]

            cursor.execute(
                """
                INSERT INTO office.employee_leave_audit_log
                    (leave_id, action, old_data, new_data, changed_by_user_id)
                VALUES
                    (%s, %s, %s::jsonb, %s::jsonb, %s)
                """,
                (
                    leave_id,
                    "create",
                    None,
                    json.dumps(
                        {
                            "employee_id": employee_id,
                            "leave_type_id": leave_type_id,
                            "is_paid": is_paid,
                            "reason": reason,
                            "requested_start_date": requested_start_date,
                            "requested_end_date": requested_end_date,
                            "requested_start_half": requested_start_half,
                            "requested_end_half": requested_end_half,
                            "status": "pending",
                        },
                        default=str,
                    ),
                    created_by_user_id,
                ),
            )
        conn.commit()
    return leave_id


def set_leave_request_decision(
    *,
    leave_id: int,
    status: str,
    approved_start_date: date | None,
    approved_end_date: date | None,
    approved_start_half: bool,
    approved_end_half: bool,
    decision_note: str | None,
    decided_by_user_id: int | None,
) -> bool:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    status,
                    approved_start_date,
                    approved_end_date,
                    approved_start_half,
                    approved_end_half,
                    decision_note,
                    decided_by_user_id
                FROM office.employee_leave_requests
                WHERE leave_id = %s
                """,
                (leave_id,),
            )
            current = cursor.fetchone()
            if not current:
                return False

            updates = {
                "status": status,
                "approved_start_date": approved_start_date,
                "approved_end_date": approved_end_date,
                "approved_start_half": approved_start_half,
                "approved_end_half": approved_end_half,
                "decision_note": decision_note,
                "decided_by_user_id": decided_by_user_id,
            }

            old_changes = {}
            new_changes = {}
            for key, value in updates.items():
                if current.get(key) != value:
                    old_changes[key] = current.get(key)
                    new_changes[key] = value

            if not new_changes:
                return True

            cursor.execute(
                """
                UPDATE office.employee_leave_requests
                SET
                    status = %s,
                    approved_start_date = %s,
                    approved_end_date = %s,
                    approved_start_half = %s,
                    approved_end_half = %s,
                    decision_note = %s,
                    decided_at = now(),
                    decided_by_user_id = %s,
                    updated_at = now(),
                    updated_by_user_id = %s
                WHERE leave_id = %s
                """,
                (
                    status,
                    approved_start_date,
                    approved_end_date,
                    approved_start_half,
                    approved_end_half,
                    decision_note,
                    decided_by_user_id,
                    decided_by_user_id,
                    leave_id,
                ),
            )

            cursor.execute(
                """
                INSERT INTO office.employee_leave_audit_log
                    (leave_id, action, old_data, new_data, changed_by_user_id)
                VALUES
                    (%s, %s, %s::jsonb, %s::jsonb, %s)
                """,
                (
                    leave_id,
                    "decision",
                    json.dumps(old_changes, default=str) if old_changes else None,
                    json.dumps(new_changes, default=str) if new_changes else None,
                    decided_by_user_id,
                ),
            )
        conn.commit()
    return True


def update_leave_request(
    *,
    leave_id: int,
    employee_id: int,
    leave_type_id: int,
    is_paid: bool,
    reason: str | None,
    requested_start_date: date,
    requested_end_date: date,
    requested_start_half: bool,
    requested_end_half: bool,
    updated_by_user_id: int | None,
) -> bool:
    with _conn() as conn:
        with conn.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT
                    employee_id,
                    leave_type_id,
                    is_paid,
                    reason,
                    status,
                    requested_start_date,
                    requested_end_date,
                    requested_start_half,
                    requested_end_half
                FROM office.employee_leave_requests
                WHERE leave_id = %s
                """,
                (leave_id,),
            )
            current = cursor.fetchone()
            if not current:
                return False
            if current.get("status") != "pending":
                return False

            updates = {
                "employee_id": employee_id,
                "leave_type_id": leave_type_id,
                "is_paid": is_paid,
                "reason": reason,
                "requested_start_date": requested_start_date,
                "requested_end_date": requested_end_date,
                "requested_start_half": requested_start_half,
                "requested_end_half": requested_end_half,
            }

            old_changes = {}
            new_changes = {}
            for key, value in updates.items():
                if current.get(key) != value:
                    old_changes[key] = current.get(key)
                    new_changes[key] = value

            if not new_changes:
                return True

            cursor.execute(
                """
                UPDATE office.employee_leave_requests
                SET
                    employee_id = %s,
                    leave_type_id = %s,
                    is_paid = %s,
                    reason = %s,
                    requested_start_date = %s,
                    requested_end_date = %s,
                    requested_start_half = %s,
                    requested_end_half = %s,
                    updated_at = now(),
                    updated_by_user_id = %s
                WHERE leave_id = %s
                """,
                (
                    employee_id,
                    leave_type_id,
                    is_paid,
                    reason,
                    requested_start_date,
                    requested_end_date,
                    requested_start_half,
                    requested_end_half,
                    updated_by_user_id,
                    leave_id,
                ),
            )

            cursor.execute(
                """
                INSERT INTO office.employee_leave_audit_log
                    (leave_id, action, old_data, new_data, changed_by_user_id)
                VALUES
                    (%s, %s, %s::jsonb, %s::jsonb, %s)
                """,
                (
                    leave_id,
                    "update",
                    json.dumps(old_changes, default=str) if old_changes else None,
                    json.dumps(new_changes, default=str) if new_changes else None,
                    updated_by_user_id,
                ),
            )
        conn.commit()
    return True
