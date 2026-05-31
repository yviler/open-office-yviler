from .config import DevConfig, Config
import datetime as dt
from flask import Flask, redirect, url_for
from flask_sqlalchemy import SQLAlchemy
from jinja2 import StrictUndefined
from flask_login import LoginManager

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "auth.login"


@login_manager.user_loader
def load_user(user_id):
    from app.models.office.users import OfficeUser as User
    user = db.session.get(User, int(user_id))
    return user

def create_app(config_class=DevConfig):
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )

    app.config.from_object(config_class)
    app.config.setdefault("SQLALCHEMY_DATABASE_URI", Config.DATABASE_URL)
    app.config.setdefault("PERMANENT_SESSION_LIFETIME", dt.timedelta(days=7))

    app.jinja_env.undefined = StrictUndefined

    db.init_app(app)
    login_manager.init_app(app)

    from app.views.office import office_bp          # office hub
    from app.views.admin import admin_bp            # admin hub
    from app.views.auth import auth_bp              # auth
    from app.views.api import api_bp

    app.register_blueprint(office_bp, url_prefix="/office")
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(api_bp, url_prefix="/api")

    register_filters(app)

    @app.route("/")
    def index():
        return redirect(url_for("auth.login"))
    return app

def register_filters(app):
    @app.template_filter("idr")
    def format_idr(value):
        try:
            v = float(value or 0)
        except (TypeError, ValueError):
            return value
        return "{:,.0f}".format(v)

    @app.template_filter("ddmmyyyy")
    def format_ddmmyyyy(value):
        import datetime as dt
        if isinstance(value, (dt.date, dt.datetime)):
            return value.strftime("%d/%m/%Y")
        return value
