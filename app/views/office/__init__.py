from flask import Blueprint, flash, redirect, request, url_for
from flask_login import current_user

# Office blueprint hub; routes are registered in submodules.
office_bp = Blueprint("office", __name__)

# Limit cashier role to cashier endpoints only.
_CASHIER_ALLOWED_ENDPOINTS = {
    "office.cashier_dashboard",
    "office.cashier_input",
    "office.cashier_day",
    "office.cashier_line_edit",
}


@office_bp.before_request
def _restrict_cashier_access():
    if not current_user.is_authenticated:
        return None
    if getattr(current_user, "role", None) != "cashier":
        return None
    if request.endpoint in _CASHIER_ALLOWED_ENDPOINTS:
        return None
    flash("Akses hanya untuk laporan kasir.")
    return redirect(url_for("office.cashier_dashboard"))

# Import routes to attach them to the blueprint.
from . import (  # noqa: F401,E402
    dashboard,
    pasar,
    bills,
    wallet,
    vendors,
    employees,
    stock,
    cashier,
)
