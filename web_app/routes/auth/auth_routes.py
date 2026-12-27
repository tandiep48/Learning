from flask import Blueprint, request, jsonify
from flask_login import login_user, logout_user, login_required, current_user, UserMixin
from werkzeug.security import check_password_hash

from entity.user.service import (
    MAX_PASSWORD_LEN,
    MAX_USERNAME_LEN,
    UserServiceError,
    has_forbidden_chars,
    get_user_auth_by_username,
    get_user_auth_by_id,
    username_or_email_exists,
    create_user,
)
from entity.role.service import DEFAULT_ROLE, get_permissions
from entity.user.google_service import UnverifiedAccountError, get_or_create_google_user
from entity.user.profile_service import record_login
from routes.auth.verification_routes import send_first_code
from service import google_auth_service, mail_service
from service.i18n_service import t
from service.gcs_service import avatar_url
from service.token_service import generate_auth_token
from service.rate_limit import limiter, AUTH_LIMIT

auth_bp = Blueprint('auth', __name__)
DEFAULT_HANZI_FONT = 'Noto Sans'
DEFAULT_HANZI_SCRIPT = 'simplified'
DEFAULT_UI_LANGUAGE = 'vi'

class User(UserMixin):
    def __init__(self, id, username, email, level, avatar_path=None, hanzi_font=None, hanzi_script=None, ui_language=None, role=None, account=None):
        self.id = id
        self.username = username
        self.email = email
        self.level = level
        self.avatar_path = avatar_path
        self.hanzi_font = hanzi_font or DEFAULT_HANZI_FONT
        self.hanzi_script = hanzi_script or DEFAULT_HANZI_SCRIPT
        self.ui_language = ui_language or DEFAULT_UI_LANGUAGE
        self.role = role or DEFAULT_ROLE
        # Profile details and sign-in state (User.to_auth_dict)
        account = account or {}
        self.full_name = account.get('full_name')
        self.target_level = account.get('target_level')
        self.learning_goal = account.get('learning_goal')
        self.daily_goal_minutes = account.get('daily_goal_minutes')
        self.created_at = account.get('created_at')
        self.email_verified = bool(account.get('email_verified'))
        self.google_linked = bool(account.get('google_linked'))

def get_user_by_username(username):
    return get_user_auth_by_username(username)

def get_user_by_id(user_id):
    data = get_user_auth_by_id(user_id)
    return _build_user(data) if data else None

def _build_user(data: dict) -> User:
    return User(
        data['id'], data['username'], data['email'], data['level'],
        data.get('avatar_path'), data.get('hanzi_font'), data.get('hanzi_script'), data.get('ui_language'),
        data.get('role'), data,
    )

def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "level": user.level,
        "avatar_path": user.avatar_path,
        "avatar_url": avatar_url(user.avatar_path),
        "hanzi_font": user.hanzi_font,
        "hanzi_script": user.hanzi_script,
        "ui_language": user.ui_language,
        "role": user.role,
        "permissions": sorted(get_permissions(user.role)),
        "full_name": user.full_name,
        "target_level": user.target_level,
        "learning_goal": user.learning_goal,
        "daily_goal_minutes": user.daily_goal_minutes,
        "created_at": user.created_at,
        "google_linked": user.google_linked,
        "email_verified": user.email_verified,
        # False while mail is off: nobody could get a code, so nobody is reminded.
        "verification_required": not user.email_verified and mail_service.is_configured(),
    }

def _ok(data, status_code: int = 200):
    return jsonify({"success": True, "data": data}), status_code

def _error(message: str, status_code: int):
    return jsonify({"success": False, "error": message}), status_code

def _json_object() -> dict:
    """The JSON request body, or {} when it is missing, malformed or not an object."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}

def _text(data: dict, key: str) -> str:
    """A string field of the body; any other JSON type reads as empty."""
    value = data.get(key)
    return value if isinstance(value, str) else ''

def _start_session(user_data: dict, status_code: int = 200):
    """Sign the account in with a session cookie and return it."""
    user = _build_user(user_data)
    login_user(user)
    record_login(user.id)
    return _ok(_serialize_user(user), status_code)

def _check_credentials(data: dict):
    """(user_data, None) for a valid username + password, else (None, error response).

    Malformed input is rejected before it reaches the database or the password
    hash. The lookup itself is a bound-parameter ORM query. A password is not
    checked for inner spaces here, so accounts that already use one can sign in.
    """
    username = _text(data, 'username').strip()
    password = _text(data, 'password')
    if not username or not password.strip():
        return None, _error(t('flash.fill_all_fields'), 400)
    if has_forbidden_chars(username):
        return None, _error(t('flash.username_no_spaces'), 400)
    if len(username) > MAX_USERNAME_LEN or len(password) > MAX_PASSWORD_LEN:
        return None, _error(t('flash.invalid_login'), 401)

    user_data = get_user_by_username(username)
    # A Google-only account has no password hash to check.
    if (not user_data or not user_data['password']
            or not check_password_hash(user_data['password'], password)):
        return None, _error(t('flash.invalid_login'), 401)
    return user_data, None

# ---------------------------------------------------------------------------
# JSON API — used by the Next.js frontend (yi-chinese-manage).
# Session-cookie based: login_user() / current_user drive Flask-Login, these
# endpoints speak JSON. Requires CORS(app, supports_credentials=True) in app.py
# and the frontend to fetch with credentials: 'include'. The former Jinja
# login/register/logout pages were removed with the template layer.
# ---------------------------------------------------------------------------

@auth_bp.route('/api/auth/login', methods=['POST'])
@limiter.limit(AUTH_LIMIT)
def api_login():
    if current_user.is_authenticated:
        return _ok(_serialize_user(current_user))

    user_data, failure = _check_credentials(_json_object())
    if failure:
        return failure

    return _start_session(user_data)


@auth_bp.route('/api/auth/config', methods=['GET'])
def api_auth_config():
    """What the sign-in page needs to know before anyone signs in."""
    return _ok({"google_client_id": google_auth_service.client_id()})


@auth_bp.route('/api/auth/google', methods=['POST'])
@limiter.limit(AUTH_LIMIT)
def api_google_login():
    """Sign in, or up, with the ID token from Google's button: {"credential": "..."}."""
    if current_user.is_authenticated:
        return _ok(_serialize_user(current_user))

    credential = _text(_json_object(), 'credential')
    if not credential:
        return _error(t('google.invalid'), 400)
    try:
        identity = google_auth_service.verify_credential(credential)
        user_data = get_or_create_google_user(identity)
    except google_auth_service.GoogleAuthError as exc:
        return _error(t(f'google.{exc.key}'), exc.status_code)
    except UnverifiedAccountError as exc:
        return _error(t('google.account_unverified'), exc.status_code)
    except UserServiceError as exc:
        return _error(exc.message, exc.status_code)
    return _start_session(user_data)


@auth_bp.route('/api/auth/token', methods=['POST'])
@limiter.limit(AUTH_LIMIT)
def api_token():
    """Mobile bearer-token login. Same credential check as `api_login`, but
    instead of starting a cookie session it returns a signed token the client
    sends as `Authorization: Bearer <token>` on every subsequent call. The
    `request_loader` in app.py verifies it, so all `@login_required` routes
    accept it transparently."""
    user_data, failure = _check_credentials(_json_object())
    if failure:
        return failure

    user = _build_user(user_data)
    record_login(user.id)
    return _ok({"token": generate_auth_token(user.id), "user": _serialize_user(user)})


@auth_bp.route('/api/auth/register', methods=['POST'])
@limiter.limit(AUTH_LIMIT)
def api_register():
    if current_user.is_authenticated:
        return _ok(_serialize_user(current_user))

    data = _json_object()
    username = _text(data, 'username').strip()
    email = _text(data, 'email').strip()
    password = _text(data, 'password')
    if not username or not email or not password:
        return _error(t('flash.fill_all_fields'), 400)

    if has_forbidden_chars(username):
        return _error(t('flash.username_no_spaces'), 400)
    if has_forbidden_chars(password):
        return _error(t('flash.password_no_spaces'), 400)

    if username_or_email_exists(username, email):
        return _error(t('flash.user_exists'), 409)

    try:
        create_user({"username": username, "email": email, "password": password, "level": 1})
    except UserServiceError as exc:
        return _error(exc.message, exc.status_code)

    user_data = get_user_by_username(username)
    send_first_code(user_data['id'])
    return _start_session(user_data, 201)


@auth_bp.route('/api/auth/logout', methods=['POST'])
@login_required
def api_logout():
    logout_user()
    return _ok({"message": "Logged out."})


@auth_bp.route('/api/auth/me', methods=['GET'])
def api_me():
    if not current_user.is_authenticated:
        return _error("Not authenticated.", 401)
    return _ok(_serialize_user(current_user))
