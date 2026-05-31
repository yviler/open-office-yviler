from flask import Blueprint, render_template, request, redirect, url_for, flash, make_response, session
from flask_login import login_user, logout_user, login_required, current_user
import bcrypt
from flask import current_app
from utils.db.auth import authenticate

auth_bp = Blueprint("auth", __name__)

@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        role = getattr(current_user, "role", None)
        if role == "cashier":
            return redirect(url_for("office.cashier_dashboard"))
        if role == "staff":
            return redirect(url_for("office.office_dashboard"))
        return redirect(url_for("admin.admin_dashboard"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""

        user = authenticate(username, password)
        if user:
            session.permanent = False
            login_user(user, remember=True)
            flash("Logged in successfully.", "success")
            if user.role == "cashier":
                return redirect(url_for("office.cashier_dashboard"))
            if user.role == "staff":
                return redirect(url_for("office.office_dashboard"))
            else:
                return redirect(url_for("admin.admin_dashboard"))
        else:
            flash("Username atau Password salah.", "danger")
    return render_template("login.html")

@auth_bp.route("/logout", methods=["GET", "POST"])
@login_required
def logout():
    session.clear()
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
