"""
routes/student_progress/student_progress_admin_routes.py
---------------------------------------------------------
Read-only reports on students, for roles holding student_progress:read (admin and
analyst). Accounts that are not students answer 404.

Prefix: /api/admin/student-progress

Endpoints:
    POST /query                        → students with key numbers      StudentQuery
    GET  /<int:user_id>                → one student's progress
    POST /<int:user_id>/activity/query → activity per day/week/month    ActivityQuery
"""

from flask import Blueprint, jsonify

from entity.student_progress.schemas import ActivityQuery, StudentQuery
from entity.student_progress.service import (
    StudentProgressError,
    get_activity,
    get_student_progress,
    list_students,
)
from routes.auth.permissions import guard_admin_blueprint
from routes.validation import RequestValidationError, parse_body

student_progress_admin_bp = Blueprint(
    "student_progress_admin", __name__, url_prefix="/api/admin/student-progress"
)
guard_admin_blueprint(student_progress_admin_bp, "student_progress")


@student_progress_admin_bp.errorhandler(RequestValidationError)
def _invalid_body(exc):
    return exc.response()


@student_progress_admin_bp.errorhandler(StudentProgressError)
def _refused(exc):
    return jsonify({"success": False, "error": exc.message}), exc.status_code


def _ok(data):
    return jsonify({"success": True, "data": data})


@student_progress_admin_bp.route("/query", methods=["POST"])
def list_students_endpoint():
    return _ok(list_students(**parse_body(StudentQuery).model_dump()))


@student_progress_admin_bp.route("/<int:user_id>", methods=["GET"])
def student_progress_endpoint(user_id):
    return _ok(get_student_progress(user_id))


@student_progress_admin_bp.route("/<int:user_id>/activity/query", methods=["POST"])
def student_activity_endpoint(user_id):
    return _ok(get_activity(user_id, **parse_body(ActivityQuery).model_dump()))
