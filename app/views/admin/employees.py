from decimal import Decimal, InvalidOperation
from utils.input_parsers import normalize_money
import datetime

from flask import render_template, request, flash, redirect, url_for
from flask_login import login_required, current_user

from . import admin_bp
from utils.db.employees import (
    get_employee_list,
    get_employee_list_admin,
    get_employee_summary,
    get_employee_loans,
    get_employee_loan_summary,
    get_employee_pay_settings,
    set_employee_base_pay,
    update_employee_raise,
    update_employee_raises_bulk,
    get_employee_by_id,
    get_employee_raise_history,
    get_employee_audit_log,
    employee_name_exists,
    add_employee,
    update_employee_profile,
    get_employee_attendance_monthly,
    ensure_employee_attendance_monthly,
    upsert_employee_attendance_monthly,
    get_attendance_period,
    upsert_attendance_period,
    approve_employee_loan,
    update_employee_loan_monthly,
)
from utils.db.leaves import (
    get_leave_types,
    add_leave_type,
    get_leave_requests,
    get_leave_requests_overlapping,
    set_leave_request_decision,
)
from utils.db.holidays import get_holidays_between
from utils.leave_utils import calculate_leave_length, format_leave_length, iter_dates
from utils.db.payroll import (
    payroll_run_exists,
    create_payroll_run,
    create_payroll_lines,
    apply_payroll_loan_payments,
    get_payroll_runs,
    get_payroll_run,
    get_payroll_lines,
    get_payroll_totals,
    get_payroll_summary_by_method,
    get_payroll_summary_by_bank,
    get_payroll_preview_lines,
    get_payroll_preview_loan_issues,
)
from utils.db.wallet import get_wallet_list, isWalletValid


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


def _calendar_bounds(period_start: datetime.date) -> tuple[datetime.date, datetime.date, datetime.date]:
    period_end = (
        (period_start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
        - datetime.timedelta(days=1)
    )
    calendar_start = period_start - datetime.timedelta(days=period_start.weekday())
    calendar_end = period_end + datetime.timedelta(days=(6 - period_end.weekday()))
    return period_end, calendar_start, calendar_end


def _build_leave_calendar(
    period_start: datetime.date,
    period_end: datetime.date,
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
            start_date = leave["requested_start_date"]
            end_date = leave["requested_end_date"]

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
        pending_names = sorted(bucket.get("pending_names", []))
        approved_names = sorted(bucket.get("approved_names", []))
        holiday_names = holiday_map.get(day, [])
        week.append(
            {
                "date": day,
                "in_month": day.month == period_start.month,
                "pending_count": bucket["pending"],
                "approved_count": bucket["approved"],
                "pending_names": pending_names,
                "approved_names": approved_names,
                "has_pending": bucket["pending"] > 0,
                "has_approved": bucket["approved"] > 0,
                "holiday_names": holiday_names,
                "is_holiday": bool(holiday_names),
            }
        )
        if len(week) == 7:
            weeks.append(week)
            week = []
    if week:
        weeks.append(week)
    return weeks


def _render_employees_dashboard(
    employee_pay_inputs: dict[int, dict[str, str]] | None = None,
):
    summary = get_employee_summary()
    loan_summary = get_employee_loan_summary()
    pay_settings = get_employee_pay_settings()
    employees = get_employee_list_admin()
    base_pay = pay_settings["base_pay"] or Decimal("0")
    total_payroll = Decimal("0")

    for employee in employees:
        employee_id = employee["employee_id"]
        current_raise = employee.get("raise_amount") or Decimal("0")
        current_total = base_pay + current_raise
        input_payload = (
            employee_pay_inputs.get(employee_id)
            if employee_pay_inputs and employee_id in employee_pay_inputs
            else None
        )
        raw_raise = input_payload["raise_input"] if input_payload else str(current_raise)
        raw_total = input_payload["total_pay_input"] if input_payload else str(current_total)
        preview_raise = current_raise
        if input_payload:
            parsed_total = None
            parsed_raise = None
            try:
                parsed_total = Decimal(normalize_money(raw_total) or "")
            except InvalidOperation:
                parsed_total = None
            try:
                parsed_raise = Decimal(normalize_money(raw_raise) or "")
            except InvalidOperation:
                parsed_raise = None

            if parsed_total is not None and parsed_total >= base_pay:
                preview_raise = parsed_total - base_pay
            elif parsed_raise is not None and parsed_raise >= 0:
                preview_raise = parsed_raise

        employee["raise_input"] = raw_raise
        employee["total_pay_input"] = raw_total
        employee["preview_total_pay"] = base_pay + preview_raise
        if employee.get("is_active"):
            total_payroll += employee["preview_total_pay"]

    return render_template(
        "admin/employees/dashboard.html",
        employees=employees,
        active_employees=summary["active_employees"],
        active_loans=summary["active_loans"],
        active_debt=loan_summary["active_debt"],
        latest_payroll=summary["latest_payroll"],
        base_pay=base_pay,
        base_pay_updated_at=pay_settings["updated_at"],
        total_payroll=total_payroll,
        today=datetime.date.today().isoformat(),
    )


def _render_employees_payroll(
    *,
    preview: dict | None = None,
    form_values: dict | None = None,
):
    payrolls = get_payroll_runs()
    wallets = [w for w in get_wallet_list() if w["is_active"]]
    payroll_id_raw = request.args.get("payroll_id")
    payroll_id = None
    if payroll_id_raw:
        try:
            payroll_id = int(payroll_id_raw)
        except ValueError:
            payroll_id = None
    if payroll_id is None and payrolls:
        payroll_id = payrolls[0]["payroll_id"]

    payroll = get_payroll_run(payroll_id) if payroll_id else None
    lines = get_payroll_lines(payroll_id) if payroll_id else []
    totals = get_payroll_totals(payroll_id) if payroll_id else {
        "total_salary": 0,
        "total_deductions": 0,
        "total_paid": 0,
    }
    method_summary = get_payroll_summary_by_method(payroll_id) if payroll_id else []
    bank_summary = get_payroll_summary_by_bank(payroll_id) if payroll_id else []

    default_form_values = {
        "period_start": "",
        "period_end": "",
        "run_date": datetime.date.today().isoformat(),
        "wallet_id": "",
        "description": "",
    }
    if form_values:
        default_form_values.update(form_values)

    return render_template(
        "admin/employees/payroll.html",
        payrolls=payrolls,
        payroll=payroll,
        lines=lines,
        totals=totals,
        method_summary=method_summary,
        bank_summary=bank_summary,
        wallets=wallets,
        preview=preview,
        form_values=default_form_values,
    )


def _parse_payroll_run_form():
    form_values = {
        "period_start": (request.form.get("period_start") or "").strip(),
        "period_end": (request.form.get("period_end") or "").strip(),
        "run_date": (request.form.get("run_date") or "").strip(),
        "description": (request.form.get("description") or "").strip(),
        "wallet_id": (request.form.get("wallet_id") or "").strip(),
    }

    if not form_values["period_start"] or not form_values["period_end"] or not form_values["run_date"]:
        raise ValueError("Periode dan tanggal run wajib diisi.")

    try:
        period_start = datetime.date.fromisoformat(form_values["period_start"])
        period_end = datetime.date.fromisoformat(form_values["period_end"])
        run_date = datetime.date.fromisoformat(form_values["run_date"])
    except ValueError:
        raise ValueError("Format tanggal payroll tidak valid.")

    if period_start > period_end:
        raise ValueError("Tanggal awal periode harus sebelum tanggal akhir.")

    wallet_id = None
    if form_values["wallet_id"]:
        try:
            wallet_id = int(form_values["wallet_id"])
        except ValueError:
            raise ValueError("Metode pembayaran tidak valid.")
        if not isWalletValid(wallet_id):
            raise ValueError("Wallet tidak aktif atau tidak ditemukan.")

    return {
        "period_start": period_start,
        "period_end": period_end,
        "run_date": run_date,
        "description": form_values["description"] or None,
        "wallet_id": wallet_id,
        "form_values": form_values,
    }


@admin_bp.get("/employees")
@login_required
def employees_dashboard():
    return _render_employees_dashboard()


@admin_bp.route("/employees/new", methods=["GET", "POST"])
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
            return render_template("admin/employees/add.html", form=form_data)

        join_date = None
        if join_date_raw:
            try:
                join_date = datetime.date.fromisoformat(join_date_raw)
            except ValueError:
                flash("Format tanggal masuk tidak valid.")
                return render_template("admin/employees/add.html", form=form_data)

        if employee_name_exists(full_name):
            flash("Nama karyawan sudah terdaftar.")
            return render_template("admin/employees/add.html", form=form_data)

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
        return redirect(url_for("admin.employees_dashboard"))

    return render_template("admin/employees/add.html", form={})


@admin_bp.route("/employees/<int:employee_id>/edit", methods=["GET", "POST"])
@login_required
def employees_edit(employee_id: int):
    employee = get_employee_by_id(employee_id)
    if not employee:
        flash("Karyawan tidak ditemukan.")
        return redirect(url_for("admin.employees_dashboard"))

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
                "admin/employees/edit.html", employee=employee, form=form_data
            )

        join_date = None
        if join_date_raw:
            try:
                join_date = datetime.date.fromisoformat(join_date_raw)
            except ValueError:
                flash("Format tanggal masuk tidak valid.")
                return render_template(
                    "admin/employees/edit.html", employee=employee, form=form_data
                )

        leave_date = None
        if leave_date_raw:
            try:
                leave_date = datetime.date.fromisoformat(leave_date_raw)
            except ValueError:
                flash("Format tanggal keluar tidak valid.")
                return render_template(
                    "admin/employees/edit.html", employee=employee, form=form_data
                )

        if employee_name_exists(full_name, employee_id=employee_id):
            flash("Nama karyawan sudah terdaftar.")
            return render_template(
                "admin/employees/edit.html", employee=employee, form=form_data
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
        return redirect(url_for("admin.employees_dashboard"))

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
        "admin/employees/edit.html", employee=employee, form=form_data
    )


@admin_bp.get("/employees/attendance")
@login_required
def employees_attendance():
    period_start = _parse_period_start(request.args.get("period"))
    rows = get_employee_attendance_monthly(period_start)
    period_value = period_start.strftime("%Y-%m")
    next_month = (period_start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    period_ready = any(row["attendance_id"] is not None for row in rows)
    period_settings = get_attendance_period(period_start)
    default_days = (next_month - period_start).days
    days_in_month = (
        period_settings["days_in_month"] if period_settings else default_days
    )
    return render_template(
        "admin/employees/attendance.html",
        rows=rows,
        period_start=period_start,
        period_value=period_value,
        next_period_value=next_month.strftime("%Y-%m"),
        period_ready=period_ready,
        days_in_month=days_in_month,
        period_note=period_settings["note"] if period_settings else "",
    )


@admin_bp.post("/employees/attendance/refresh")
@login_required
def employees_attendance_refresh():
    period_start = _parse_period_start(request.form.get("period"))
    inserted = ensure_employee_attendance_monthly(
        period_start, getattr(current_user, "user_id", None)
    )
    if inserted:
        flash(f"Absensi bulan {period_start.strftime('%m/%Y')} dibuat ({inserted} karyawan).")
    else:
        flash("Absensi bulan tersebut sudah tersedia.")
    return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))


@admin_bp.post("/employees/attendance/period")
@login_required
def employees_attendance_period():
    period_start = _parse_period_start(request.form.get("period"))
    days_raw = (request.form.get("days_in_month") or "").strip()
    note = (request.form.get("note") or "").strip()
    if not days_raw:
        flash("Jumlah hari wajib diisi.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))
    try:
        days_in_month = int(days_raw)
    except ValueError:
        flash("Jumlah hari tidak valid.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))
    if days_in_month <= 0:
        flash("Jumlah hari harus lebih dari 0.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))

    upsert_attendance_period(
        period_start=period_start,
        days_in_month=days_in_month,
        note=note or None,
        updated_by_user_id=getattr(current_user, "user_id", None),
    )
    flash("Jumlah hari bulan disimpan.")
    return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))


@admin_bp.post("/employees/attendance/<int:employee_id>")
@login_required
def employees_attendance_update(employee_id: int):
    period_start = _parse_period_start(request.form.get("period"))
    period_settings = get_attendance_period(period_start)
    employees = get_employee_list(include_inactive=False)
    employee_ids = {emp["employee_id"] for emp in employees}
    if employee_id not in employee_ids:
        flash("Karyawan tidak ditemukan.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))

    def _parse_count(field_name: str) -> int | None:
        raw = request.form.get(field_name) or ""
        if raw == "":
            return None
        try:
            value = int(raw)
        except ValueError:
            return None
        return value

    present_count = _parse_count("present_count")
    cuti_count = _parse_count("cuti_count")
    izin_count = _parse_count("izin_count")
    sick_count = _parse_count("sick_count")
    absent_count = _parse_count("absent_count")
    note = (request.form.get("note") or "").strip()

    counts = {
        "hadir": present_count,
        "cuti": cuti_count,
        "izin": izin_count,
        "sakit": sick_count,
        "absent": absent_count,
    }
    if any(value is None for value in counts.values()):
        flash("Semua jumlah absensi wajib diisi dengan angka.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))
    if any(value < 0 for value in counts.values()):
        flash("Jumlah absensi tidak boleh negatif.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))

    next_month = (period_start.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    total_days = (
        period_settings["days_in_month"] if period_settings else (next_month - period_start).days
    )
    if sum(counts.values()) != total_days:
        flash("Jumlah absensi harus sama dengan jumlah hari bulan.")
        return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))

    upsert_employee_attendance_monthly(
        employee_id=employee_id,
        period_start=period_start,
        present_count=present_count,
        cuti_count=cuti_count,
        izin_count=izin_count,
        sick_count=sick_count,
        absent_count=absent_count,
        note=note or None,
        updated_by_user_id=getattr(current_user, "user_id", None),
    )
    flash("Absensi diperbarui.")
    return redirect(url_for("admin.employees_attendance", period=period_start.strftime("%Y-%m")))


@admin_bp.post("/employees/base-pay")
@login_required
def employees_base_pay():
    base_pay_raw = (request.form.get("base_pay") or "").strip()
    if not base_pay_raw:
        flash("Base pay wajib diisi.")
        return redirect(url_for("admin.employees_dashboard"))
    try:
        base_pay = Decimal(normalize_money(base_pay_raw) or "")
    except InvalidOperation:
        flash("Base pay tidak valid.")
        return redirect(url_for("admin.employees_dashboard"))
    if base_pay < 0:
        flash("Base pay tidak boleh negatif.")
        return redirect(url_for("admin.employees_dashboard"))

    set_employee_base_pay(base_pay)
    flash("Base pay diperbarui.")
    return redirect(url_for("admin.employees_dashboard"))


@admin_bp.post("/employees/<int:employee_id>/raise")
@login_required
def employees_raise_update(employee_id):
    raise_raw = (request.form.get("raise_amount") or "").strip()
    if raise_raw == "":
        flash("Nominal kenaikan wajib diisi.")
        return redirect(url_for("admin.employees_dashboard"))
    try:
        raise_amount = Decimal(normalize_money(raise_raw) or "")
    except InvalidOperation:
        flash("Nominal kenaikan tidak valid.")
        return redirect(url_for("admin.employees_dashboard"))
    if raise_amount < 0:
        flash("Nominal kenaikan tidak boleh negatif.")
        return redirect(url_for("admin.employees_dashboard"))

    if update_employee_raise(
        employee_id, raise_amount, getattr(current_user, "user_id", None)
    ):
        flash("Nominal kenaikan diperbarui.")
    else:
        flash("Karyawan tidak ditemukan.")
    return redirect(url_for("admin.employees_dashboard"))


@admin_bp.post("/employees/raises/bulk")
@login_required
def employees_raise_bulk_update():
    employee_ids_raw = request.form.getlist("employee_id")
    if not employee_ids_raw:
        flash("Tidak ada data kenaikan yang dikirim.")
        return redirect(url_for("admin.employees_dashboard"))

    employees = get_employee_list_admin()
    employee_map = {employee["employee_id"]: employee for employee in employees}
    employee_pay_inputs: dict[int, dict[str, str]] = {}
    raise_updates: list[tuple[int, Decimal]] = []
    seen_ids: set[int] = set()
    base_pay = get_employee_pay_settings()["base_pay"] or Decimal("0")

    for employee_id_raw in employee_ids_raw:
        try:
            employee_id = int(employee_id_raw)
        except (TypeError, ValueError):
            flash("Ada karyawan yang tidak valid pada form bulk.")
            return _render_employees_dashboard()

        if employee_id in seen_ids:
            continue
        seen_ids.add(employee_id)

        employee = employee_map.get(employee_id)
        if not employee:
            flash("Ada karyawan yang tidak ditemukan pada form bulk.")
            return _render_employees_dashboard()

        raise_raw = (request.form.get(f"raise_amount_{employee_id}") or "").strip()
        total_pay_raw = (request.form.get(f"total_pay_{employee_id}") or "").strip()
        employee_pay_inputs[employee_id] = {
            "raise_input": raise_raw,
            "total_pay_input": total_pay_raw,
        }

        if total_pay_raw == "":
            flash(f"Total gaji untuk {employee['full_name']} wajib diisi.")
            return _render_employees_dashboard(employee_pay_inputs)
        try:
            total_pay = Decimal(normalize_money(total_pay_raw) or "")
        except InvalidOperation:
            flash(f"Total gaji untuk {employee['full_name']} tidak valid.")
            return _render_employees_dashboard(employee_pay_inputs)

        if total_pay < base_pay:
            flash(
                f"Total gaji untuk {employee['full_name']} tidak boleh lebih kecil dari base pay."
            )
            return _render_employees_dashboard(employee_pay_inputs)

        raise_amount = total_pay - base_pay

        raise_updates.append((employee_id, raise_amount))

    result = update_employee_raises_bulk(
        raise_updates,
        getattr(current_user, "user_id", None),
    )
    if result["missing_ids"]:
        flash("Sebagian karyawan tidak ditemukan saat menyimpan perubahan.")
        return _render_employees_dashboard(employee_pay_inputs)

    if result["updated_count"] > 0:
        flash(
            f"Kenaikan gaji berhasil diperbarui untuk {result['updated_count']} karyawan."
        )
    else:
        flash("Tidak ada perubahan nominal kenaikan.")
    return redirect(url_for("admin.employees_dashboard"))


@admin_bp.get("/employees/<int:employee_id>")
@login_required
def employees_detail(employee_id: int):
    employee = get_employee_by_id(employee_id)
    if not employee:
        flash("Karyawan tidak ditemukan.")
        return redirect(url_for("admin.employees_dashboard"))

    pay_settings = get_employee_pay_settings()
    raise_history = get_employee_raise_history(employee_id)
    audit_logs = get_employee_audit_log(employee_id)
    total_pay = (pay_settings["base_pay"] or 0) + (employee.get("raise_amount") or 0)
    return render_template(
        "admin/employees/detail.html",
        employee=employee,
        base_pay=pay_settings["base_pay"],
        total_pay=total_pay,
        raise_history=raise_history,
        audit_logs=audit_logs,
    )


@admin_bp.get("/employees/payroll")
@login_required
def employees_payroll():
    return _render_employees_payroll()


@admin_bp.post("/employees/payroll/preview")
@login_required
def employees_payroll_preview():
    try:
        payload = _parse_payroll_run_form()
    except ValueError as exc:
        flash(str(exc))
        return _render_employees_payroll(
            form_values={
                "period_start": (request.form.get("period_start") or "").strip(),
                "period_end": (request.form.get("period_end") or "").strip(),
                "run_date": (request.form.get("run_date") or "").strip(),
                "wallet_id": (request.form.get("wallet_id") or "").strip(),
                "description": (request.form.get("description") or "").strip(),
            }
        )

    preview_lines = get_payroll_preview_lines(
        payload["period_start"],
        payload["wallet_id"],
    )
    preview_totals = {
        "total_salary": sum((row["gross_salary"] or Decimal("0") for row in preview_lines), Decimal("0")),
        "total_deductions": sum((row["total_deduction"] or Decimal("0") for row in preview_lines), Decimal("0")),
        "total_paid": sum((row["final_amount"] or Decimal("0") for row in preview_lines), Decimal("0")),
    }
    preview = {
        "period_start": payload["period_start"],
        "period_end": payload["period_end"],
        "run_date": payload["run_date"],
        "wallet_id": payload["wallet_id"],
        "lines": preview_lines,
        "totals": preview_totals,
        "loan_issues": get_payroll_preview_loan_issues(payload["period_start"]),
    }
    return _render_employees_payroll(
        preview=preview,
        form_values=payload["form_values"],
    )


@admin_bp.post("/employees/payroll/run")
@login_required
def employees_payroll_run():
    try:
        payload = _parse_payroll_run_form()
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for("admin.employees_payroll"))

    period_start = payload["period_start"]
    period_end = payload["period_end"]
    run_date = payload["run_date"]
    wallet_id = payload["wallet_id"]
    description = payload["description"]

    if payroll_run_exists(period_start, period_end):
        flash("Payroll untuk periode tersebut sudah ada.")
        return redirect(url_for("admin.employees_payroll"))

    payroll_id = create_payroll_run(
        period_start=period_start,
        period_end=period_end,
        run_date=run_date,
        description=description or None,
    )
    inserted = create_payroll_lines(payroll_id, wallet_id)
    apply_payroll_loan_payments(payroll_id, run_date, wallet_id)
    flash(f"Payroll dibuat ({inserted} karyawan).")
    return redirect(url_for("admin.employees_payroll", payroll_id=payroll_id))


@admin_bp.get("/employees/loans")
@login_required
def employees_loans():
    loans = get_employee_loans()
    summary = get_employee_loan_summary()
    return render_template(
        "admin/employees/loans.html",
        loans=loans,
        summary=summary,
        today=datetime.date.today().isoformat(),
    )


@admin_bp.post("/employees/loans/<int:loan_id>/approve")
@login_required
def employees_loans_approve(loan_id):
    if approve_employee_loan(loan_id):
        flash("Pinjaman disetujui.")
    else:
        flash("Pinjaman tidak ditemukan atau sudah diproses.")
    return redirect(url_for("admin.employees_loans"))


@admin_bp.post("/employees/loans/<int:loan_id>/monthly")
@login_required
def employees_loans_monthly(loan_id):
    monthly_raw = request.form.get("monthly_deduction") or ""
    if not monthly_raw:
        flash("Potongan bulanan belum diisi.")
        return redirect(url_for("admin.employees_loans"))
    try:
        monthly_deduction = Decimal(normalize_money(monthly_raw) or "")
    except InvalidOperation:
        flash("Potongan bulanan tidak valid.")
        return redirect(url_for("admin.employees_loans"))
    if monthly_deduction < 0:
        flash("Potongan bulanan tidak boleh negatif.")
        return redirect(url_for("admin.employees_loans"))

    if update_employee_loan_monthly(loan_id, monthly_deduction):
        flash("Potongan bulanan diperbarui.")
    else:
        flash("Pinjaman tidak ditemukan.")
    return redirect(url_for("admin.employees_loans"))


@admin_bp.get("/employees/leaves")
@login_required
def employees_leaves():
    period_start = _parse_period_start(request.args.get("period"))
    period_end, calendar_start, calendar_end = _calendar_bounds(period_start)
    leave_types = get_leave_types(include_inactive=True)
    leaves = get_leave_requests()
    holidays = get_holidays_between(calendar_start, calendar_end, country_code="ID")
    calendar_leaves = get_leave_requests_overlapping(calendar_start, calendar_end)

    summary = {
        "pending": sum(1 for leave in leaves if leave["status"] == "pending"),
        "approved": sum(1 for leave in leaves if leave["status"] == "approved"),
        "denied": sum(1 for leave in leaves if leave["status"] == "denied"),
        "cancelled": sum(1 for leave in leaves if leave["status"] == "cancelled"),
    }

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
        approved_start = leave.get("approved_start_date") or leave.get("requested_start_date")
        approved_end = leave.get("approved_end_date") or leave.get("requested_end_date")
        leave["approved_start_value"] = approved_start.isoformat() if approved_start else ""
        leave["approved_end_value"] = approved_end.isoformat() if approved_end else ""
        leave["approved_start_half_value"] = (
            leave.get("approved_start_half")
            if leave.get("approved_start_date")
            else leave.get("requested_start_half")
        )
        leave["approved_end_half_value"] = (
            leave.get("approved_end_half")
            if leave.get("approved_end_date")
            else leave.get("requested_end_half")
        )

    calendar_weeks = _build_leave_calendar(
        period_start,
        period_end,
        calendar_start,
        calendar_end,
        calendar_leaves,
        holidays,
    )

    prev_period = (period_start - datetime.timedelta(days=1)).replace(day=1)
    next_period = (period_start + datetime.timedelta(days=32)).replace(day=1)

    return render_template(
        "admin/employees/leaves.html",
        leave_types=leave_types,
        leaves=leaves,
        summary=summary,
        period_start=period_start,
        period_end=period_end,
        period_value=period_start.strftime("%Y-%m"),
        prev_period_value=prev_period.strftime("%Y-%m"),
        next_period_value=next_period.strftime("%Y-%m"),
        calendar_weeks=calendar_weeks,
        holidays=holidays,
    )


@admin_bp.post("/employees/leaves/types")
@login_required
def employees_leaves_types_add():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Nama jenis cuti wajib diisi.")
        return redirect(url_for("admin.employees_leaves"))

    leave_type_id = add_leave_type(
        name=name,
        created_by_user_id=getattr(current_user, "user_id", None),
    )
    if leave_type_id:
        flash("Jenis cuti ditambahkan.")
    else:
        flash("Jenis cuti sudah ada atau tidak valid.")
    return redirect(url_for("admin.employees_leaves"))


@admin_bp.post("/employees/leaves/<int:leave_id>/decision")
@login_required
def employees_leaves_decision(leave_id: int):
    action = (request.form.get("action") or "approve").lower()
    decision_note = (request.form.get("decision_note") or "").strip()
    period_value = request.form.get("period") or ""

    if action == "approve":
        approved_start_raw = (
            request.form.get("approved_start_date")
            or request.form.get("requested_start_date")
            or ""
        )
        approved_end_raw = (
            request.form.get("approved_end_date")
            or request.form.get("requested_end_date")
            or ""
        )
        approved_start_half = bool(request.form.get("approved_start_half"))
        approved_end_half = bool(request.form.get("approved_end_half"))

        if not approved_start_raw or not approved_end_raw:
            flash("Tanggal approval wajib diisi.")
            return redirect(url_for("admin.employees_leaves", period=period_value))
        try:
            approved_start_date = datetime.date.fromisoformat(approved_start_raw)
            approved_end_date = datetime.date.fromisoformat(approved_end_raw)
        except ValueError:
            flash("Tanggal approval tidak valid.")
            return redirect(url_for("admin.employees_leaves", period=period_value))
        if approved_start_date > approved_end_date:
            flash("Tanggal approval tidak sesuai.")
            return redirect(url_for("admin.employees_leaves", period=period_value))
        if approved_start_date == approved_end_date and approved_start_half and approved_end_half:
            flash("Cuti setengah hari hanya bisa pilih salah satu di tanggal yang sama.")
            return redirect(url_for("admin.employees_leaves", period=period_value))

        status = "approved"
    elif action == "deny":
        status = "denied"
        approved_start_date = None
        approved_end_date = None
        approved_start_half = False
        approved_end_half = False
    elif action == "cancel":
        status = "cancelled"
        approved_start_date = None
        approved_end_date = None
        approved_start_half = False
        approved_end_half = False
    else:
        flash("Aksi tidak dikenali.")
        return redirect(url_for("admin.employees_leaves", period=period_value))

    if set_leave_request_decision(
        leave_id=leave_id,
        status=status,
        approved_start_date=approved_start_date,
        approved_end_date=approved_end_date,
        approved_start_half=approved_start_half,
        approved_end_half=approved_end_half,
        decision_note=decision_note or None,
        decided_by_user_id=getattr(current_user, "user_id", None),
    ):
        if status == "approved":
            flash("Cuti disetujui.")
        elif status == "denied":
            flash("Cuti ditolak.")
        else:
            flash("Cuti dibatalkan.")
    else:
        flash("Pengajuan cuti tidak ditemukan.")

    return redirect(url_for("admin.employees_leaves", period=period_value))
