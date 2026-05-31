from flask import Blueprint

api_bp = Blueprint("api", __name__)

from . import pasar  # noqa: F401,E402
from . import vendors  # noqa: F401,E402
from . import pos  # noqa: F401,E402
