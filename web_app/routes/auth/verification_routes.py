"""
routes/auth/verification_routes.py
-----------------------------------
Email verification for the signed-in account.

    POST /api/auth/verify-email/send   → email a new code
    POST /api/auth/verify-email        → confirm it, body {"code": "123456"}

`send_first_code` mails the first code after sign-up without holding up the response.
"""
import threading

from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user, login_required

from entity.email_verification.service import (
    CODE_TTL,
    VerificationError,
    confirm_code,
    discard_code,
    issue_code,
)
from service import mail_service
from service.i18n_service import t, translate
from service.rate_limit import SENSITIVE_WRITE_LIMIT, limiter

verification_bp = Blueprint("verification", __name__, url_prefix="/api/auth/verify-email")


def _error(key: str, status_code: int):
    return jsonify({"success": False, "error": t(f"verification.{key}")}), status_code


def _send(issued: dict) -> None:
    lang = issued["lang"]
    minutes = int(CODE_TTL.total_seconds() // 60)
    body = translate("verification.mail_body", lang)
    mail_service.send_mail(
        issued["email"],
        translate("verification.mail_subject", lang),
        body.replace("{code}", issued["code"]).replace("{minutes}", str(minutes)),
    )


def _send_or_discard(user_id: int, issued: dict) -> None:
    try:
        _send(issued)
    except mail_service.MailError as exc:
        print(f"Verification mail failed for user {user_id}: {exc}")
        discard_code(user_id)


def send_first_code(user_id: int) -> None:
    """Best effort: the banner lets the user ask for another code."""
    if not mail_service.is_configured():
        return
    try:
        issued = issue_code(user_id, current_app.secret_key)
    except Exception as exc:
        print(f"Could not issue a verification code for user {user_id}: {exc}")
        return
    threading.Thread(target=_send_or_discard, args=(user_id, issued), daemon=True).start()


@verification_bp.route("/send", methods=["POST"])
@limiter.limit(SENSITIVE_WRITE_LIMIT)
@login_required
def send_code_endpoint():
    if not mail_service.is_configured():
        return _error("mail_off", 503)
    try:
        issued = issue_code(current_user.id, current_app.secret_key)
        _send(issued)
    except VerificationError as exc:
        return _error(exc.key, exc.status_code)
    except mail_service.MailError as exc:
        print(f"Verification mail failed for user {current_user.id}: {exc}")
        discard_code(current_user.id)
        return _error("mail_failed", 502)
    return jsonify({"success": True, "data": {"email": issued["email"]}})


@verification_bp.route("", methods=["POST"])
@limiter.limit(SENSITIVE_WRITE_LIMIT)
@login_required
def confirm_code_endpoint():
    data = request.get_json(silent=True)
    code = data.get("code") if isinstance(data, dict) else None
    code = "".join(code.split()) if isinstance(code, str) else ""
    if len(code) != 6 or not (code.isascii() and code.isdigit()):
        return _error("wrong_code", 400)
    try:
        confirm_code(current_user.id, code, current_app.secret_key)
    except VerificationError as exc:
        return _error(exc.key, exc.status_code)
    return jsonify({"success": True, "data": {"email_verified": True}})
