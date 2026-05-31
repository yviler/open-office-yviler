from functools import wraps

from flask import Blueprint, flash, redirect, url_for
from flask_login import current_user

# Admin blueprint hub; routes are registered in submodules.
admin_bp = Blueprint("admin", __name__)

# Allow admin dashboard access for admin, viewer, or manager roles.
ADMIN_ROLES = {"admin", "viewer", "manager"}


def admin_role_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for("auth.login"))
        if getattr(current_user, "role", None) not in ADMIN_ROLES:
            flash("Akses ditolak.")
            return redirect(url_for("office.office_dashboard"))
        return view_func(*args, **kwargs)

    return wrapper


@admin_bp.before_request
@admin_role_required
def _enforce_admin_role():
    return None

# Import routes to attach them to the blueprint.
from . import (  # noqa: F401,E402
    dashboard,
    cashier,
    pasar,
    stock,
    wallet,
    bills,
    vendors,
    employees,
    approvals,
    reports,
    users,
)
