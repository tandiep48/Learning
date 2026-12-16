"""
routes/trainer_record/trainer_record_admin_routes.py
-----------------------------------------------------
Admin API over all learners' trainer answers. These are users' records, so they
use the user:read / user:write permissions.

Prefix: /api/admin/trainer-record

Endpoints:
    POST /activity/query  → activity per day/week/month        ActivityQuery
    POST /old-data/query  → counts a level's current answers   {"level": 1-9}
    POST /old-data        → marks them as old data             {"level": 1-9}
"""

from flask import Blueprint, jsonify

from entity.trainer_record.schemas import ActivityQuery, OldDataRequest
from entity.trainer_record.service import get_activity, mark_old_data, preview_old_data
from routes.auth.permissions import guard_admin_blueprint
from routes.validation import RequestValidationError, parse_body

trainer_record_admin_bp = Blueprint(
    "trainer_record_admin", __name__, url_prefix="/api/admin/trainer-record"
)
guard_admin_blueprint(trainer_record_admin_bp, "user")


@trainer_record_admin_bp.errorhandler(RequestValidationError)
def _invalid_body(exc):
    return exc.response()


def _ok(data):
    return jsonify({"success": True, "data": data})


@trainer_record_admin_bp.route("/activity/query", methods=["POST"])
def activity_endpoint():
    return _ok(get_activity(**parse_body(ActivityQuery).model_dump()))


@trainer_record_admin_bp.route("/old-data/query", methods=["POST"])
def preview_old_data_endpoint():
    return _ok(preview_old_data(parse_body(OldDataRequest).level))


@trainer_record_admin_bp.route("/old-data", methods=["POST"])
def mark_old_data_endpoint():
    return _ok(mark_old_data(parse_body(OldDataRequest).level))
