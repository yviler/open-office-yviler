from app.views.office import cashier as office_cashier
from . import admin_bp

admin_bp.add_url_rule(
    "/cashier",
    view_func=office_cashier.cashier_dashboard,
    methods=["GET"],
)
admin_bp.add_url_rule(
    "/cashier/input",
    view_func=office_cashier.cashier_input,
    methods=["GET", "POST"],
)
admin_bp.add_url_rule(
    "/cashier/day",
    view_func=office_cashier.cashier_day,
    methods=["GET"],
)
admin_bp.add_url_rule(
    "/cashier/day/<date>",
    view_func=office_cashier.cashier_day,
    methods=["GET"],
)
admin_bp.add_url_rule(
    "/cashier/day/<date>/update",
    view_func=office_cashier.cashier_day_update,
    methods=["POST"],
)
admin_bp.add_url_rule(
    "/cashier/day/<date>/cancel",
    view_func=office_cashier.cashier_day_cancel,
    methods=["POST"],
)
admin_bp.add_url_rule(
    "/cashier/lines/<int:line_id>/edit",
    view_func=office_cashier.cashier_line_edit,
    methods=["GET", "POST"],
)
