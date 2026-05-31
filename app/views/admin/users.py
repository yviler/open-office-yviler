from . import admin_bp
from flask_login import login_required
from flask import render_template, redirect, request, Response, url_for
from utils.db.users import (
    getAllUser,
    getUserInfo
)

@admin_bp.get("/users")
@login_required
def user_dashboards():
    users = getAllUser()
    return render_template(
        "admin/users/dashboard.html",
        users=users
    )
    
@admin_bp.get("/edit/user/<int:user_id>")
@login_required
def edit_user(user_id: int):
    user = getUserInfo(user_id)
    return render_template(
        "admin/users/edit_user.html",
        user = user
    )

@admin_bp.route("/create/user")
@login_required
def create_user():
    if request.method == "POST":
        username = request.form.get("username")
        name = request.form.get("name")
        password = request.form.get("pass") or ""
        password2 = request.form.get("pass2") or ""

        if password != password2:
            return redirect(url_for("admin.create_user"))
        
    return render_template(
        "admin/users/create_user.html"
    )