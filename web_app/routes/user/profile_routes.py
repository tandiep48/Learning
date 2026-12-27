"""
routes/user/profile_routes.py
------------------------------
PUT /api/user/profile — the signed-in learner edits their own optional details:
any subset of { full_name, target_level, learning_goal, daily_goal_minutes }.
"""
from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required

from entity.user.profile_service import update_profile
from entity.user.service import UserServiceError
from service.rate_limit import SENSITIVE_WRITE_LIMIT, limiter

profile_bp = Blueprint("profile", __name__, url_prefix="/api/user/profile")


@profile_bp.route("", methods=["PUT"])
@limiter.limit(SENSITIVE_WRITE_LIMIT)
@login_required
def update_profile_endpoint():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "Request body must be a JSON object."}), 400
    try:
        return jsonify({"success": True, "data": update_profile(current_user.id, data)})
    except UserServiceError as exc:
        return jsonify({"success": False, "error": exc.message}), exc.status_code
