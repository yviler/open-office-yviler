import datetime
import math
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from utils.input_parsers import normalize_money

from flask import render_template, request, flash, redirect, url_for
from flask_login import login_required
from flask_login import current_user

from . import office_bp
from app import db
from app.models.office.approvals import ApprovalRequest
from app.models.office.employees import EmployeeLoan
from utils.db.employees import (
    get_employee_list,
    get_employee_summary,
    employee_name_exists,
    add_employee,
    get_employee_by_id,
    update_employee_profile,
    get_employee_attendance_monthly,
    ensure_employee_attendance_monthly,
    upsert_employee_attendance_monthly,
    get_attendance_period,
    upsert_attendance_period,
    set_attendance_period_status,
    upsert_employee_attendance_monthly_bulk,
    get_attendance_month_overview,
    get_employee_loans,
    get_employee_loan_summary,
    add_employee_loan_request,
    approve_employee_loan,
    update_employee_loan_monthly,
)
from utils.db.leaves import (
    get_leave_types,
    get_leave_requests,
    get_leave_requests_overlapping,
    add_leave_request,
    update_leave_request,
)
from utils.db.holidays import get_holidays_between
from utils.leave_utils import calculate_leave_length, format_leave_length, iter_dates


def _parse_period_start(period_raw: str | None) -> datetime.date:
    if not period_raw:
        return datetime.date.today().replace(day=1)
    try:
        if len(period_raw) == 7:
            year, month = period_raw.split("-", 1)
            return datetime.date(int(year), int(month), 1)
        return datetime.date.fromisoformat(period_raw).replace(day=1)
    except ValueError:
        return datetime.date.today().replace(day=1)


def _calendar_bounds(
    period_start: datetime.date,
) -> tuple[datetime.date, datetime.date, datetime.date]:
    period_end = (
        (period_start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        - datetime.timedelta(days=1)
    )
    calendar_start = period_start - datetime.timedelta(days=period_start.weekday())
    calendar_end = period_end + datetime.timedelta(days=(6 - period_end.weekday()))
    return period_end, calendar_start, calendar_end


def _build_leave_calendar(
    period_start: datetime.date,
    calendar_start: datetime.date,
    calendar_end: datetime.date,
    leaves: list[dict],
    holidays: list[dict],
) -> list[list[dict]]:
    holiday_map: dict[datetime.date, list[str]] = {}
    for holiday in holidays:
        holiday_map.setdefault(holiday["holiday_date"], []).append(holiday["name"])

    leave_map: dict[datetime.date, dict[str, object]] = {}
    for leave in leaves:
        if (
            leave["status"] == "approved"
            and leave.get("approved_start_date")
            and leave.get("approved_end_date")
        ):
            start_date = leave["approved_start_date"]
            end_date = leave["approved_end_date"]
        else:
            start_date = leave.get("requested_start_date")
            end_date = leave.get("requested_end_date")

        if not start_date or not end_date:
            continue

        for day in iter_dates(start_date, end_date):
            if day < calendar_start or day > calendar_end:
                continue
            bucket = leave_map.setdefault(
                day,
                {
                    "pending": 0,
                    "approved": 0,
                    "pending_names": set(),
                    "approved_names": set(),
                },
            )
            if leave["status"] == "approved":
                bucket["approved"] += 1
                bucket["approved_names"].add(leave["full_name"])
            else:
                bucket["pending"] += 1
                bucket["pending_names"].add(leave["full_name"])

    weeks: list[list[dict]] = []
    week: list[dict] = []
    for day in iter_dates(calendar_start, calendar_end):
        bucket = leave_map.get(day, {"pending": 0, "approved": 0})
        week.append(
            {
                "date": day,
                "in_month": day.month == period_start.month,
                "pending_count": bucket["pending"],
                "approved_count": bucket["approved"],
                "pending_names": sorted(bucket.get("pending_names", [])),
                "approved_names": sorted(bucket.get("approved_names", [])),
                "has_pending": bucket["pending"] > 0,
                "has_approved": bucket["approved"] > 0,
                "holiday_names": holiday_map.get(day, []),
                "is_holiday": bool(holiday_map.get(day)),
            }
        )
        if len(week) == 7:
            weeks.append(week)
            week = []

    if week:
        weeks.append(week)
    return weeks


def _compute_approved_leave_totals(all_leaves: list[dict]) -> dict[int, float]:
    """Returns total approved leave days per employee_id across all leaves."""
    totals: dict[int, float] = {}
    for leave in all_leaves:
        if leave.get("status") != "approved":
            continue
        emp_id = leave["employee_id"]
        start = leave.get("approved_start_date") or leave.get("requested_start_date")
        end = leave.get("approved_end_date") or leave.get("requested_end_date")
        start_half = (
            leave.get("approved_start_half")
            if leave.get("approved_start_date")
            else leave.get("requested_start_half")
        )
        end_half = (
            leave.get("approved_end_half")
            if leave.get("approved_end_date")
            else leave.get("requested_end_half")
        )
        length = calculate_leave_length(start, end, start_half, end_half)
        totals[emp_id] = totals.get(emp_id, 0.0) + length
    return totals


def _build_monthly_leave_summary(
    period_start: datetime.date,
    period_end: datetime.date,
    leaves: list[dict],
    approved_totals: dict[int, float] | None = None,
) -> dict[str, list[dict]]:
    summary = {"pending": [], "approved": []}

    for leave in leaves:
        if leave["status"] == "approved":
            start_date = leave.get("approved_start_date") or leave.get("requested_start_date")
            end_date = leave.get("approved_end_date") or leave.get("requested_end_date")
            start_half = (
                leave.get("approved_start_half")
                if leave.get("approved_start_date")
                else leave.get("requested_start_half")
            )
            end_half = (
                leave.get("approved_end_half")
                if leave.get("approved_end_date")
                else leave.get("requested_end_half")
            )
        else:
            start_date = leave.get("requested_start_date")
            end_date = leave.get("requested_end_date")
            start_half = leave.get("requested_start_half")
            end_half = leave.get("requested_end_half")

        if (
            leave["status"] not in summary
            or not start_date
            or not end_date
            or start_date > period_end
            or end_date < period_start
        ):
            continue

        emp_id = leave["employee_id"]
        total_approved = (approved_totals or {}).get(emp_id, 0.0)

        summary[leave["status"]].append(
            {
                "leave_id": leave["leave_id"],
                "full_name": leave["full_name"],
                "employee_role": leave.get("employee_role"),
                "leave_type": leave["leave_type"],
                "is_paid": leave["is_paid"],
                "reason": leave.get("reason"),
                "start_date": start_date,
                "end_date": end_date,
                "start_half": start_half,
                "end_half": end_half,
                "total_approved_days": format_leave_length(total_approved),
            }
        )

    for status in summary:
        summary[status].sort(
            key=lambda item: (item["start_date"], item["end_date"], item["full_name"])
        )

    return summary


def _prepare_leave_rows(leaves: list[dict]) -> None:
    for leave in leaves:
        leave["requested_length"] = format_leave_length(
            calculate_leave_length(
                leave.get("requested_start_date"),
                leave.get("requested_end_date"),
                leave.get("requested_start_half"),
                leave.get("requested_end_half"),
            )
        )
        if leave.get("approved_start_date") and leave.get("approved_end_date"):
            leave["approved_length"] = format_leave_length(
                calculate_leave_length(
                    leave.get("approved_start_date"),
                    leave.get("approved_end_date"),
                    leave.get("approved_start_half"),
                    leave.get("approved_end_half"),
                )
            )
        else:
            leave["approved_length"] = None


def _leave_page_context(period_raw: str | None) -> dict:
    period_start = _parse_period_start(period_raw)
    period_end, calendar_start, calendar_end = _calendar_bounds(period_start)
    leave_types = get_leave_types(include_inactive=False)
    employees = get_employee_list(include_inactive=False)
    leaves = get_leave_requests()
    holidays = get_holidays_between(calendar_start, calendar_end, country_code="ID")
    calendar_leaves = get_leave_requests_overlapping(calendar_start, calendar_end)

    _prepare_leave_rows(leaves)

    approved_totals = _compute_approved_leave_totals(leaves)

    summary = {
        "pending": sum(1 for leave in leaves if leave["status"] == "pending"),
        "approved": sum(1 for leave in leaves if leave["status"] == "approved"),
        "denied": sum(1 for leave in leaves if leave["status"] == "denied"),
        "cancelled": sum(1 for leave in leaves if leave["status"] == "cancelled"),
    }

    prev_period = (period_start - datetime.timedelta(days=1)).replace(day=1)
    next_period = (period_start + datetime.timedelta(days=32)).replace(day=1)

    return {
        "leave_types": leave_types,
        "employees": employees,
        "leaves": leaves,
        "summary": summary,
        "today": datetime.date.today().isoformat(),
        "period_start": period_start,
        "period_end": period_end,
        "period_value": period_start.strftime("%Y-%m"),
        "prev_period_value": prev_period.strftime("%Y-%m"),
        "next_period_value": next_period.strftime("%Y-%m"),
        "calendar_weeks": _build_leave_calendar(
            period_start,
            calendar_start,
            calendar_end,
            calendar_leaves,
            holidays,
        ),
        "monthly_leave_summary": _build_monthly_leave_summary(
            period_start,
            period_end,
            calendar_leaves,
            approved_totals=approved_totals,
        ),
    }


def _employees_leaves_redirect(period_value: str | None):
    if period_value:
        return redirect(url_for("office.employees_leaves", period=period_value))
    return redirect(url_for("office.employees_leaves"))


def _attendance_period_key(period_start: datetime.date) -> int:
    return (period_start.year * 100) + period_start.month


def _attendance_default_days(period_start: datetime.date) -> int:
    next_month = (period_start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    return (next_month - period_start).days


def _attendance_snapshot(
    *,
    period_start: datetime.date,
    rows: list[dict],
    days_in_month: int,
    note: str | None,
    status: str,
) -> dict:
    serialized_rows = []
    for row in rows:
        loan_deduction = row.get("loan_deduction_override")
        if loan_deduction is None:
            loan_deduction = row.get("effective_loan_deduction") or Decimal("0")
        serialized_rows.append(
            {
                "employee_id": row["employee_id"],
                "full_name": row.get("full_name"),
                "present_count": int(row.get("present_count") or 0),
                "cuti_count": int(row.get("cuti_count") or 0),
                "izin_count": int(row.get("izin_count") or 0),
                "sick_count": int(row.get("sick_count") or 0),
                "absent_count": int(row.get("absent_count") or 0),
                "note": (row.get("note") or "").strip() or None,
                "loan_deduction_override": str(loan_deduction or Decimal("0")),
            }
        )

    return {
        "period": period_start.strftime("%Y-%m"),
        "days_in_month": days_in_month,
        "note": note or None,
        "status": status,
        "row_count": len(serialized_rows),
        "rows": serialized_rows,
    }


def _attendance_month_cards(period_start: datetime.date) -> list[dict]:
    overview_rows = get_attendance_month_overview(period_start.year)
    cards: list[dict] = []
    today = datetime.date.today().replace(day=1)

    for item in overview_rows:
        month_start = item["period_start"]
        attendance_count = item.get("attendance_count") or 0
        status = item.get("status")
        if status == "submitted":
            state_label = "Submitted"
            tone = "submitted"
        elif attendance_count > 0 or item.get("days_in_month"):
            state_label = "Draft"
            tone = "draft"
        else:
            state_label = "Kosong"
            tone = "empty"
        cards.append(
            {
                "period_start": month_start,
                "period_value": month_start.strftime("%Y-%m"),
                "month_label": month_start.strftime("%b"),
                "month_number": month_start.month,
                "is_selected": month_start == period_start,
                "is_current_month": month_start == today,
                "attendance_count": attendance_count,
                "state_label": state_label,
                "tone": tone,
            }
        )
    return cards


def _attendance_page_context(period_start: datetime.date) -> dict:
    rows = get_employee_attendance_monthly(period_start)
    period_settings = get_attendance_period(period_start)
    default_days = _attendance_default_days(period_start)
    days_in_month = period_settings["days_in_month"] if period_settings else default_days
    period_status = (
        period_settings["status"]
        if period_settings and period_settings.get("status")
        else "draft"
    )
    pending_request = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "employee_attendance_monthly_change",
            ApprovalRequest.entity_id == _attendance_period_key(period_start),
            ApprovalRequest.status == "pending",
        )
        .first()
    )

    for row in rows:
        row["present_count"] = row.get("present_count") or 0
        row["cuti_count"] = row.get("cuti_count") or 0
        row["izin_count"] = row.get("izin_count") or 0
        row["sick_count"] = row.get("sick_count") or 0
        row["absent_count"] = row.get("absent_count") or 0
        row["loan_remaining_balance"] = row.get("loan_remaining_balance") or Decimal("0")
        row["default_loan_deduction"] = row.get("default_loan_deduction") or Decimal("0")
        row["effective_loan_deduction"] = row.get("effective_loan_deduction") or Decimal("0")
        row["loan_deduction_input"] = (
            row["loan_deduction_override"]
            if row.get("loan_deduction_override") is not None
            else row["effective_loan_deduction"]
        ) or Decimal("0")
        row["has_loan"] = row["loan_remaining_balance"] > 0

    return {
        "rows": rows,
        "period_start": period_start,
        "period_value": period_start.strftime("%Y-%m"),
        "period_year": period_start.year,
        "prev_year_value": str(period_start.year - 1),
        "next_year_value": str(period_start.year + 1),
        "month_cards": _attendance_month_cards(period_start),
        "days_in_month": days_in_month,
        "period_note": period_settings["note"] if period_settings else "",
        "period_status": period_status,
        "is_submitted": period_status == "submitted",
        "pending_request": pending_request,
        "has_saved_data": any(row["attendance_id"] is not None for row in rows),
        "employees_with_loans": sum(1 for row in rows if row["has_loan"]),
        "total_loan_balance": sum((row["loan_remaining_balance"] for row in rows), Decimal("0")),
    }


def _parse_attendance_count(raw_value: str | None) -> int | None:
    raw = (raw_value or "").strip()
    if raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _parse_attendance_money(raw_value: str | None) -> Decimal | None:
    raw = (raw_value or "").strip()
    if raw == "":
        return Decimal("0")
    try:
        return Decimal(normalize_money(raw) or "")
    except InvalidOperation:
        return None


@office_bp.route("/employees", methods=["GET"])
@login_required
def employees_dashboard():
    summary = get_employee_summary()
    employees = get_employee_list()
    return render_template(
        "office/employees/dashboard.html",
        employees=employees,
        active_employees=summary["active_employees"],
        active_loans=summary["active_loans"],
        latest_payroll=summary["latest_payroll"],
        today=datetime.date.today().isoformat(),
    )


@office_bp.route("/employees/new", methods=["GET", "POST"])
@login_required
def employees_new():
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        nickname = (request.form.get("nickname") or "").strip()
        role = (request.form.get("role") or "").strip()
        join_date_raw = request.form.get("join_date") or ""
        status_raw = request.form.get("status") or "active"
        national_id = (request.form.get("national_id") or "").strip()
        bank_name = (request.form.get("bank_name") or "").strip()
        bank_account_no = (request.form.get("bank_account_no") or "").strip()
        note = (request.form.get("note") or "").strip()

        form_data = {
            "full_name": full_name,
            "nickname": nickname,
            "role": role,
            "join_date": join_date_raw,
            "status": status_raw,
            "national_id": national_id,
            "bank_name": bank_name,
            "bank_account_no": bank_account_no,
            "note": note,
        }

        if not full_name:
            flash("Nama lengkap wajib diisi.")
            return render_template("office/employees/add.html", form=form_data)

        join_date = None
        if join_date_raw:
            try:
                join_date = datetime.date.fromisoformat(join_date_raw)
            except ValueError:
                flash("Format tanggal masuk tidak valid.")
                return render_template("office/employees/add.html", form=form_data)

        if employee_name_exists(full_name):
            flash("Nama karyawan sudah terdaftar.")
            return render_template("office/employees/add.html", form=form_data)

        is_active = status_raw == "active"

        employee_id = add_employee(
            full_name=full_name,
            nickname=nickname or None,
            role=role or None,
            join_date=join_date,
            is_active=is_active,
            national_id=national_id or None,
            bank_name=bank_name or None,
            bank_account_no=bank_account_no or None,
            note=note or None,
        )
        flash(f"Karyawan {full_name} berhasil ditambahkan (ID {employee_id}).")
        return redirect(url_for("office.employees_dashboard"))

    return render_template("office/employees/add.html", form={})


@office_bp.route("/employees/<int:employee_id>/edit", methods=["GET", "POST"])
@login_required
def employees_edit(employee_id: int):
    employee = get_employee_by_id(employee_id)
    if not employee:
        flash("Karyawan tidak ditemukan.")
        return redirect(url_for("office.employees_dashboard"))

    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        nickname = (request.form.get("nickname") or "").strip()
        role = (request.form.get("role") or "").strip()
        join_date_raw = request.form.get("join_date") or ""
        leave_date_raw = request.form.get("leave_date") or ""
        status_raw = request.form.get("status") or "active"
        national_id = (request.form.get("national_id") or "").strip()
        bank_name = (request.form.get("bank_name") or "").strip()
        bank_account_no = (request.form.get("bank_account_no") or "").strip()
        note = (request.form.get("note") or "").strip()

        form_data = {
            "full_name": full_name,
            "nickname": nickname,
            "role": role,
            "join_date": join_date_raw,
            "leave_date": leave_date_raw,
            "status": status_raw,
            "national_id": national_id,
            "bank_name": bank_name,
            "bank_account_no": bank_account_no,
            "note": note,
        }

        if not full_name:
            flash("Nama lengkap wajib diisi.")
            return render_template(
                "office/employees/edit.html", employee=employee, form=form_data
            )

        join_date = None
        if join_date_raw:
            try:
                join_date = datetime.date.fromisoformat(join_date_raw)
            except ValueError:
                flash("Format tanggal masuk tidak valid.")
                return render_template(
                    "office/employees/edit.html", employee=employee, form=form_data
                )

        leave_date = None
        if leave_date_raw:
            try:
                leave_date = datetime.date.fromisoformat(leave_date_raw)
            except ValueError:
                flash("Format tanggal keluar tidak valid.")
                return render_template(
                    "office/employees/edit.html", employee=employee, form=form_data
                )

        if employee_name_exists(full_name, employee_id=employee_id):
            flash("Nama karyawan sudah terdaftar.")
            return render_template(
                "office/employees/edit.html", employee=employee, form=form_data
            )

        is_active = status_raw == "active"

        if update_employee_profile(
            employee_id=employee_id,
            full_name=full_name,
            nickname=nickname or None,
            role=role or None,
            join_date=join_date,
            leave_date=leave_date,
            is_active=is_active,
            national_id=national_id or None,
            bank_name=bank_name or None,
            bank_account_no=bank_account_no or None,
            note=note or None,
            updated_by_user_id=getattr(current_user, "user_id", None),
        ):
            flash("Data karyawan diperbarui.")
        else:
            flash("Karyawan tidak ditemukan.")
        return redirect(url_for("office.employees_dashboard"))

    form_data = {
        "full_name": employee.get("full_name") or "",
        "nickname": employee.get("nickname") or "",
        "role": employee.get("role") or "",
        "join_date": employee.get("join_date").isoformat()
        if employee.get("join_date")
        else "",
        "leave_date": employee.get("leave_date").isoformat()
        if employee.get("leave_date")
        else "",
        "status": "active" if employee.get("is_active") else "inactive",
        "national_id": employee.get("national_id") or "",
        "bank_name": employee.get("bank_name") or "",
        "bank_account_no": employee.get("bank_account_no") or "",
        "note": employee.get("note") or "",
    }
    return render_template(
        "office/employees/edit.html", employee=employee, form=form_data
    )


@office_bp.get("/employees/attendance")
@login_required
def employees_attendance():
    period_start = _parse_period_start(request.args.get("period"))
    return render_template(
        "office/employees/attendance.html",
        **_attendance_page_context(period_start),
    )


@office_bp.post("/employees/attendance/save")
@login_required
def employees_attendance_save():
    period_start = _parse_period_start(request.form.get("period"))
    current_period = get_attendance_period(period_start)
    current_status = (
        current_period["status"]
        if current_period and current_period.get("status")
        else "draft"
    )
    action = (request.form.get("action") or "save").strip()
    days_in_month = _parse_attendance_count(request.form.get("days_in_month"))
    period_note = (request.form.get("period_note") or "").strip() or None

    if days_in_month is None:
        flash("Jumlah hari wajib diisi dengan angka.")
        return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))
    if days_in_month <= 0:
        flash("Jumlah hari harus lebih dari 0.")
        return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

    current_rows = get_employee_attendance_monthly(period_start)
    if not current_rows:
        flash("Belum ada karyawan aktif.")
        return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

    row_payloads: list[dict] = []
    for row in current_rows:
        employee_id = row["employee_id"]
        present_count = _parse_attendance_count(request.form.get(f"present_count_{employee_id}"))
        cuti_count = _parse_attendance_count(request.form.get(f"cuti_count_{employee_id}"))
        izin_count = _parse_attendance_count(request.form.get(f"izin_count_{employee_id}"))
        sick_count = _parse_attendance_count(request.form.get(f"sick_count_{employee_id}"))
        absent_count = _parse_attendance_count(request.form.get(f"absent_count_{employee_id}"))
        note = (request.form.get(f"note_{employee_id}") or "").strip() or None
        loan_deduction_override = _parse_attendance_money(
            request.form.get(f"loan_deduction_override_{employee_id}")
        )

        counts = [
            present_count,
            cuti_count,
            izin_count,
            sick_count,
            absent_count,
        ]
        if any(value is None for value in counts):
            flash(f"Jumlah absensi untuk {row['full_name']} belum lengkap atau tidak valid.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))
        if any(value < 0 for value in counts):
            flash(f"Jumlah absensi untuk {row['full_name']} tidak boleh negatif.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))
        if sum(counts) != days_in_month:
            flash(f"Total hari {row['full_name']} harus sama dengan jumlah hari bulan.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))
        if loan_deduction_override is None or loan_deduction_override < 0:
            flash(f"Potongan hutang untuk {row['full_name']} tidak valid.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

        remaining_balance = row.get("loan_remaining_balance") or Decimal("0")
        if remaining_balance <= 0 and loan_deduction_override > 0:
            flash(f"{row['full_name']} tidak punya hutang aktif untuk dipotong.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))
        if loan_deduction_override > remaining_balance:
            flash(f"Potongan hutang {row['full_name']} melebihi sisa hutang bulan ini.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

        row_payloads.append(
            {
                "employee_id": employee_id,
                "full_name": row["full_name"],
                "present_count": present_count,
                "cuti_count": cuti_count,
                "izin_count": izin_count,
                "sick_count": sick_count,
                "absent_count": absent_count,
                "note": note,
                "loan_deduction_override": loan_deduction_override,
            }
        )

    current_snapshot = _attendance_snapshot(
        period_start=period_start,
        rows=current_rows,
        days_in_month=current_period["days_in_month"] if current_period else _attendance_default_days(period_start),
        note=current_period["note"] if current_period else None,
        status=current_status,
    )
    new_snapshot = {
        "period": period_start.strftime("%Y-%m"),
        "days_in_month": days_in_month,
        "note": period_note,
        "status": "submitted" if action == "submit" else current_status,
        "row_count": len(row_payloads),
        "rows": [
            {
                "employee_id": row["employee_id"],
                "full_name": row["full_name"],
                "present_count": row["present_count"],
                "cuti_count": row["cuti_count"],
                "izin_count": row["izin_count"],
                "sick_count": row["sick_count"],
                "absent_count": row["absent_count"],
                "note": row["note"],
                "loan_deduction_override": str(row["loan_deduction_override"] or Decimal("0")),
            }
            for row in row_payloads
        ],
    }

    if current_status == "submitted":
        pending_exists = (
            db.session.query(ApprovalRequest)
            .filter(
                ApprovalRequest.entity_type == "employee_attendance_monthly_change",
                ApprovalRequest.entity_id == _attendance_period_key(period_start),
                ApprovalRequest.status == "pending",
            )
            .first()
        )
        if pending_exists:
            flash("Bulan ini sudah punya revisi absensi yang masih menunggu approval.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

        if (
            current_snapshot["days_in_month"] == new_snapshot["days_in_month"]
            and current_snapshot.get("note") == new_snapshot.get("note")
            and current_snapshot["rows"] == new_snapshot["rows"]
        ):
            flash("Tidak ada perubahan baru untuk diajukan.")
            return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

        try:
            db.session.add(
                ApprovalRequest(
                    entity_type="employee_attendance_monthly_change",
                    entity_id=_attendance_period_key(period_start),
                    action="update_submitted",
                    old_data={
                        "period": current_snapshot["period"],
                        "days_in_month": current_snapshot["days_in_month"],
                        "note": current_snapshot.get("note"),
                        "status": current_snapshot["status"],
                        "row_count": current_snapshot["row_count"],
                    },
                    new_data=new_snapshot,
                    status="pending",
                    requested_by_user_id=getattr(current_user, "user_id", None),
                )
            )
            db.session.commit()
            flash("Revisi absensi dikirim untuk approval admin.")
        except Exception:
            db.session.rollback()
            flash("Gagal mengirim revisi absensi untuk approval.")
        return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))

    upsert_attendance_period(
        period_start=period_start,
        days_in_month=days_in_month,
        note=period_note,
        updated_by_user_id=getattr(current_user, "user_id", None),
    )
    upsert_employee_attendance_monthly_bulk(
        period_start=period_start,
        rows=row_payloads,
        updated_by_user_id=getattr(current_user, "user_id", None),
    )

    if action == "submit":
        set_attendance_period_status(
            period_start=period_start,
            status="submitted",
            updated_by_user_id=getattr(current_user, "user_id", None),
            submitted_by_user_id=getattr(current_user, "user_id", None),
        )
        flash("Absensi bulan ini sudah disubmit dan terkunci untuk revisi langsung.")
    else:
        flash("Draft absensi disimpan.")
    return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))


@office_bp.post("/employees/attendance/refresh")
@login_required
def employees_attendance_refresh():
    period_start = _parse_period_start(request.form.get("period"))
    ensure_employee_attendance_monthly(period_start, getattr(current_user, "user_id", None))
    flash("Bulan absensi siap diisi dari tampilan baru.")
    return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))


@office_bp.post("/employees/attendance/period")
@login_required
def employees_attendance_period():
    period_start = _parse_period_start(request.form.get("period"))
    flash("Gunakan tombol Simpan atau Submit di halaman absensi bulanan.")
    return redirect(url_for("office.employees_attendance", period=period_start.strftime("%Y-%m")))


_MONTHS_ID = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]


def _payoff_str(months):
    if months is None:
        return "–"
    if months == 0:
        return "Lunas bulan ini"
    years, m = divmod(months, 12)
    parts = []
    if years:
        parts.append(f"{years} thn")
    if m:
        parts.append(f"{m} bln")
    return "± " + " ".join(parts)


@office_bp.route("/employees/loans", methods=["GET"])
@login_required
def employees_loans():
    loans = get_employee_loans()
    summary = get_employee_loan_summary()
    employees = get_employee_list(include_inactive=False)
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "employee_loan_monthly",
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    pending_map = {req.entity_id: req for req in pending_requests}

    today = datetime.date.today()
    current_period = today.replace(day=1)
    period_label = f"{_MONTHS_ID[current_period.month - 1]} {current_period.year}"

    # Group active loans by employee
    emp_active: dict[int, list] = defaultdict(list)
    for loan in loans:
        if loan["status"] == "active" and (loan["remaining_balance"] or 0) > 0:
            emp_active[loan["employee_id"]].append(loan)

    # Per-employee active debt summary (for pending context)
    active_debt_by_emp: dict[int, dict] = {}
    for emp_id, emp_loans in emp_active.items():
        total_remaining = sum(l["remaining_balance"] for l in emp_loans)
        total_monthly = sum(l["monthly_deduction"] or Decimal("0") for l in emp_loans)
        active_debt_by_emp[emp_id] = {
            "total_remaining": total_remaining,
            "total_monthly": total_monthly,
        }

    # Print section 1: active loans, one row per employee
    print_active = []
    for emp_id, emp_loans in emp_active.items():
        info = active_debt_by_emp[emp_id]
        total_remaining = info["total_remaining"]
        total_monthly = info["total_monthly"]
        pm = math.ceil(float(total_remaining) / float(total_monthly)) if total_monthly > 0 else None
        print_active.append({
            "full_name": emp_loans[0]["full_name"],
            "loan_count": len(emp_loans),
            "loans": emp_loans,
            "total_remaining": total_remaining,
            "total_monthly": total_monthly,
            "payoff_str": _payoff_str(pm),
        })
    print_active.sort(key=lambda x: x["full_name"])

    # Print section 2: pending loan requests
    print_pending = []
    for loan in loans:
        if loan["status"] == "pending":
            emp_id = loan["employee_id"]
            emp_info = active_debt_by_emp.get(emp_id, {})
            current_debt = emp_info.get("total_remaining", Decimal("0"))
            current_monthly = emp_info.get("total_monthly", Decimal("0"))
            new_principal = loan["principal"] or Decimal("0")
            new_monthly = loan["monthly_deduction"] or Decimal("0")
            total_debt = current_debt + new_principal
            total_monthly = current_monthly + new_monthly
            pm = math.ceil(float(total_debt) / float(total_monthly)) if total_monthly > 0 else None
            print_pending.append({
                **loan,
                "current_debt": current_debt,
                "total_debt_if_approved": total_debt,
                "total_monthly_if_approved": total_monthly,
                "payoff_str": _payoff_str(pm),
            })

    # Print section 3: monthly deductions this period
    monthly_rows = get_employee_attendance_monthly(current_period)
    print_monthly = []
    for row in monthly_rows:
        ded = row["effective_loan_deduction"] or Decimal("0")
        if ded > 0:
            remaining = row["loan_remaining_balance"] or Decimal("0")
            remaining_after = max(remaining - ded, Decimal("0"))
            pm = math.ceil(float(remaining_after) / float(ded)) if remaining_after > 0 else 0
            print_monthly.append({
                **row,
                "remaining_after": remaining_after,
                "payoff_str": _payoff_str(pm),
            })

    return render_template(
        "office/employees/loans.html",
        loans=loans,
        summary=summary,
        employees=employees,
        pending_map=pending_map,
        today=today.isoformat(),
        print_active=print_active,
        print_pending=print_pending,
        print_monthly=print_monthly,
        period_label=period_label,
        print_date=today.strftime("%d/%m/%Y"),
    )


@office_bp.get("/employees/loans/adjustments")
@login_required
def employees_loans_adjustments():
    loans = [
        loan
        for loan in get_employee_loans()
        if loan["status"] == "active" and (loan.get("remaining_balance") or 0) > 0
    ]
    pending_requests = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "employee_loan_balance_adjustment",
            ApprovalRequest.status == "pending",
        )
        .all()
    )
    pending_map = {req.entity_id: req for req in pending_requests}
    return render_template(
        "office/employees/loan_adjustments.html",
        loans=loans,
        pending_map=pending_map,
    )


@office_bp.post("/employees/loans/<int:loan_id>/adjustments/request")
@login_required
def employees_loans_adjustments_request(loan_id: int):
    new_remaining_raw = (request.form.get("new_remaining_balance") or "").strip()
    note = (request.form.get("note") or "").strip()

    if not new_remaining_raw:
        flash("Sisa hutang baru wajib diisi.")
        return redirect(url_for("office.employees_loans_adjustments"))

    try:
        new_remaining_balance = Decimal(normalize_money(new_remaining_raw) or "")
    except InvalidOperation:
        flash("Sisa hutang baru tidak valid.")
        return redirect(url_for("office.employees_loans_adjustments"))

    if new_remaining_balance < 0:
        flash("Sisa hutang baru tidak boleh negatif.")
        return redirect(url_for("office.employees_loans_adjustments"))

    loan = (
        db.session.query(EmployeeLoan)
        .filter(EmployeeLoan.loan_id == loan_id)
        .first()
    )
    if not loan:
        flash("Pinjaman tidak ditemukan.")
        return redirect(url_for("office.employees_loans_adjustments"))

    paid_total = sum((payment.amount or Decimal("0")) for payment in loan.payments)
    current_remaining_balance = max((loan.principal or Decimal("0")) - paid_total, Decimal("0"))

    if new_remaining_balance == current_remaining_balance:
        flash("Sisa hutang baru sama dengan data saat ini.")
        return redirect(url_for("office.employees_loans_adjustments"))

    pending_exists = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "employee_loan_balance_adjustment",
            ApprovalRequest.entity_id == loan_id,
            ApprovalRequest.status == "pending",
        )
        .first()
    )
    if pending_exists:
        flash("Masih ada permintaan penyesuaian hutang yang menunggu approval.")
        return redirect(url_for("office.employees_loans_adjustments"))

    adjustment_amount = new_remaining_balance - current_remaining_balance
    direction = "increase" if adjustment_amount > 0 else "decrease"

    try:
        db.session.add(
            ApprovalRequest(
                entity_type="employee_loan_balance_adjustment",
                entity_id=loan_id,
                action="adjust_balance",
                old_data={
                    "principal": str(loan.principal or 0),
                    "remaining_balance": str(current_remaining_balance),
                },
                new_data={
                    "principal": str(loan.principal or 0),
                    "remaining_balance": str(new_remaining_balance),
                    "adjustment_amount": str(abs(adjustment_amount)),
                    "adjustment_direction": direction,
                    "note": note or None,
                },
                status="pending",
                requested_by_user_id=getattr(current_user, "user_id", None),
            )
        )
        db.session.commit()
        flash("Permintaan penyesuaian hutang dikirim untuk approval admin.")
    except Exception:
        db.session.rollback()
        flash("Gagal mengirim permintaan penyesuaian hutang.")
    return redirect(url_for("office.employees_loans_adjustments"))


@office_bp.post("/employees/loans/request")
@login_required
def employees_loans_request():
    employees = get_employee_list(include_inactive=False)
    employee_ids = {emp["employee_id"] for emp in employees}
    summary = get_employee_loan_summary()
    loans = get_employee_loans()

    employee_id_raw = request.form.get("employee_id")
    principal_raw = request.form.get("principal")
    created_date_raw = request.form.get("created_date") or ""
    reason = (request.form.get("reason") or "").strip()
    note = (request.form.get("note") or "").strip()
    monthly_raw = request.form.get("monthly_deduction") or ""

    if not employee_id_raw:
        flash("Pilih karyawan untuk pinjaman.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )

    try:
        employee_id = int(employee_id_raw)
    except ValueError:
        flash("Karyawan tidak valid.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )
    if employee_id not in employee_ids:
        flash("Karyawan tidak ditemukan.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )

    if not principal_raw:
        flash("Jumlah pinjaman wajib diisi.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )

    try:
        principal = Decimal(normalize_money(principal_raw) or "")
    except InvalidOperation:
        flash("Jumlah pinjaman tidak valid.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )
    if principal <= 0:
        flash("Jumlah pinjaman harus lebih dari 0.")
        return render_template(
            "office/employees/loans.html",
            loans=loans,
            summary=summary,
            employees=employees,
            today=datetime.date.today().isoformat(),
        )

    created_date = datetime.date.today()
    if created_date_raw:
        try:
            created_date = datetime.date.fromisoformat(created_date_raw)
        except ValueError:
            flash("Tanggal pinjaman tidak valid.")
            return render_template(
                "office/employees/loans.html",
                loans=loans,
                summary=summary,
                employees=employees,
                today=datetime.date.today().isoformat(),
            )

    monthly_deduction = None
    if monthly_raw:
        try:
            monthly_deduction = Decimal(normalize_money(monthly_raw) or "")
        except InvalidOperation:
            flash("Potongan bulanan tidak valid.")
            return render_template(
                "office/employees/loans.html",
                loans=loans,
                summary=summary,
                employees=employees,
                today=datetime.date.today().isoformat(),
            )
        if monthly_deduction < 0:
            flash("Potongan bulanan tidak boleh negatif.")
            return render_template(
                "office/employees/loans.html",
                loans=loans,
                summary=summary,
                employees=employees,
                today=datetime.date.today().isoformat(),
            )

    loan_id = add_employee_loan_request(
        employee_id=employee_id,
        created_date=created_date,
        principal=principal,
        reason=reason or None,
        monthly_deduction=monthly_deduction,
        note=note or None,
    )
    flash(f"Pengajuan pinjaman dibuat (ID {loan_id}).")
    return redirect(url_for("office.employees_loans"))


@office_bp.post("/employees/loans/<int:loan_id>/approve")
@login_required
def employees_loans_approve(loan_id):
    if current_user.role not in ["admin", "viewer"]:
        flash("Akses ditolak.")
        return redirect(url_for("office.employees_loans"))

    if approve_employee_loan(loan_id):
        flash("Pinjaman disetujui.")
    else:
        flash("Pinjaman tidak ditemukan atau sudah diproses.")
    return redirect(url_for("office.employees_loans"))


@office_bp.post("/employees/loans/<int:loan_id>/monthly")
@login_required
def employees_loans_monthly(loan_id):
    monthly_raw = request.form.get("monthly_deduction") or ""
    if not monthly_raw:
        flash("Potongan bulanan belum diisi.")
        return redirect(url_for("office.employees_loans"))
    try:
        monthly_deduction = Decimal(normalize_money(monthly_raw) or "")
    except InvalidOperation:
        flash("Potongan bulanan tidak valid.")
        return redirect(url_for("office.employees_loans"))
    if monthly_deduction < 0:
        flash("Potongan bulanan tidak boleh negatif.")
        return redirect(url_for("office.employees_loans"))

    loan = (
        db.session.query(EmployeeLoan)
        .filter(EmployeeLoan.loan_id == loan_id)
        .first()
    )
    if not loan:
        flash("Pinjaman tidak ditemukan.")
        return redirect(url_for("office.employees_loans"))

    is_privileged = getattr(current_user, "role", None) in {"admin", "manager"}
    if is_privileged:
        if update_employee_loan_monthly(loan_id, monthly_deduction):
            flash("Potongan bulanan diperbarui.")
        else:
            flash("Pinjaman tidak ditemukan.")
        return redirect(url_for("office.employees_loans"))

    pending_exists = (
        db.session.query(ApprovalRequest)
        .filter(
            ApprovalRequest.entity_type == "employee_loan_monthly",
            ApprovalRequest.entity_id == loan_id,
            ApprovalRequest.status == "pending",
        )
        .first()
    )
    if pending_exists:
        flash("Masih ada permintaan potongan bulanan yang menunggu approval.")
        return redirect(url_for("office.employees_loans"))

    try:
        db.session.add(
            ApprovalRequest(
                entity_type="employee_loan_monthly",
                entity_id=loan_id,
                action="update",
                old_data={
                    "monthly_deduction": str(loan.monthly_deduction or 0),
                },
                new_data={
                    "monthly_deduction": str(monthly_deduction),
                },
                status="pending",
                requested_by_user_id=getattr(current_user, "user_id", None),
            )
        )
        db.session.commit()
        flash("Perubahan potongan bulanan dikirim untuk approval admin.")
    except Exception:
        db.session.rollback()
        flash("Gagal mengirim permintaan approval.")
    return redirect(url_for("office.employees_loans"))


@office_bp.get("/employees/leaves")
@login_required
def employees_leaves():
    return render_template(
        "office/employees/leaves.html",
        **_leave_page_context(request.args.get("period")),
    )


@office_bp.post("/employees/leaves/request")
@login_required
def employees_leaves_request():
    period_value = request.form.get("period") or request.args.get("period") or ""
    leave_types = get_leave_types(include_inactive=False)
    employees = get_employee_list(include_inactive=False)
    employee_ids = {emp["employee_id"] for emp in employees}
    leave_type_ids = {leave_type["leave_type_id"] for leave_type in leave_types}

    employee_id_raw = request.form.get("employee_id") or ""
    leave_type_raw = request.form.get("leave_type_id") or ""
    reason = (request.form.get("reason") or "").strip()
    start_date_raw = request.form.get("requested_start_date") or ""
    end_date_raw = request.form.get("requested_end_date") or ""
    is_paid_raw = request.form.get("is_paid") or "1"
    start_half = bool(request.form.get("requested_start_half"))
    end_half = bool(request.form.get("requested_end_half"))

    if not employee_id_raw:
        flash("Pilih karyawan.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )
    if not leave_type_raw:
        flash("Pilih jenis cuti.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    try:
        employee_id = int(employee_id_raw)
    except ValueError:
        flash("Karyawan tidak valid.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )
    if employee_id not in employee_ids:
        flash("Karyawan tidak ditemukan.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    try:
        leave_type_id = int(leave_type_raw)
    except ValueError:
        flash("Jenis cuti tidak valid.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )
    if leave_type_id not in leave_type_ids:
        flash("Jenis cuti tidak ditemukan.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    if not start_date_raw or not end_date_raw:
        flash("Tanggal mulai dan selesai wajib diisi.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    try:
        start_date = datetime.date.fromisoformat(start_date_raw)
        end_date = datetime.date.fromisoformat(end_date_raw)
    except ValueError:
        flash("Format tanggal cuti tidak valid.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    if start_date > end_date:
        flash("Tanggal mulai tidak boleh lebih besar dari tanggal selesai.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )
    if start_date == end_date and start_half and end_half:
        flash("Cuti setengah hari hanya bisa pilih salah satu di tanggal yang sama.")
        return render_template(
            "office/employees/leaves.html",
            **_leave_page_context(period_value),
        )

    is_paid = is_paid_raw.lower() in {"1", "true", "yes", "on"}

    leave_id = add_leave_request(
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        is_paid=is_paid,
        reason=reason or None,
        requested_start_date=start_date,
        requested_end_date=end_date,
        requested_start_half=start_half,
        requested_end_half=end_half,
        created_by_user_id=getattr(current_user, "user_id", None),
    )
    flash(f"Pengajuan cuti dibuat (ID {leave_id}).")
    return _employees_leaves_redirect(period_value)


@office_bp.post("/employees/leaves/<int:leave_id>/update")
@login_required
def employees_leaves_update(leave_id: int):
    period_value = request.form.get("period") or request.args.get("period") or ""
    if getattr(current_user, "role", None) not in {"staff", "admin", "manager"}:
        flash("Akses ditolak.")
        return _employees_leaves_redirect(period_value)

    employees = get_employee_list(include_inactive=False)
    leave_types = get_leave_types(include_inactive=False)
    employee_ids = {emp["employee_id"] for emp in employees}
    leave_type_ids = {leave_type["leave_type_id"] for leave_type in leave_types}

    employee_id_raw = request.form.get("employee_id") or ""
    leave_type_raw = request.form.get("leave_type_id") or ""
    reason = (request.form.get("reason") or "").strip()
    is_paid_raw = request.form.get("is_paid") or "1"
    start_date_raw = request.form.get("requested_start_date") or ""
    end_date_raw = request.form.get("requested_end_date") or ""
    start_half = bool(request.form.get("requested_start_half"))
    end_half = bool(request.form.get("requested_end_half"))

    if not employee_id_raw:
        flash("Pilih karyawan.")
        return _employees_leaves_redirect(period_value)
    if not leave_type_raw:
        flash("Pilih jenis cuti.")
        return _employees_leaves_redirect(period_value)

    try:
        employee_id = int(employee_id_raw)
    except ValueError:
        flash("Karyawan tidak valid.")
        return _employees_leaves_redirect(period_value)
    if employee_id not in employee_ids:
        flash("Karyawan tidak ditemukan.")
        return _employees_leaves_redirect(period_value)

    try:
        leave_type_id = int(leave_type_raw)
    except ValueError:
        flash("Jenis cuti tidak valid.")
        return _employees_leaves_redirect(period_value)
    if leave_type_id not in leave_type_ids:
        flash("Jenis cuti tidak ditemukan.")
        return _employees_leaves_redirect(period_value)

    if not start_date_raw or not end_date_raw:
        flash("Tanggal mulai dan selesai wajib diisi.")
        return _employees_leaves_redirect(period_value)

    try:
        start_date = datetime.date.fromisoformat(start_date_raw)
        end_date = datetime.date.fromisoformat(end_date_raw)
    except ValueError:
        flash("Format tanggal cuti tidak valid.")
        return _employees_leaves_redirect(period_value)

    if start_date > end_date:
        flash("Tanggal mulai tidak boleh lebih besar dari tanggal selesai.")
        return _employees_leaves_redirect(period_value)
    if start_date == end_date and start_half and end_half:
        flash("Cuti setengah hari hanya bisa pilih salah satu di tanggal yang sama.")
        return _employees_leaves_redirect(period_value)

    is_paid = is_paid_raw.lower() in {"1", "true", "yes", "on"}

    if update_leave_request(
        leave_id=leave_id,
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        is_paid=is_paid,
        reason=reason or None,
        requested_start_date=start_date,
        requested_end_date=end_date,
        requested_start_half=start_half,
        requested_end_half=end_half,
        updated_by_user_id=getattr(current_user, "user_id", None),
    ):
        flash("Tanggal cuti diperbarui.")
    else:
        flash("Pengajuan cuti tidak ditemukan atau sudah diproses.")
    return _employees_leaves_redirect(period_value)
