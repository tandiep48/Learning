"""
service/google_auth_service.py
-------------------------------
Checks the ID token that Google's sign-in button gives the browser.

GOOGLE_CLIENT_ID (OAuth client of type "Web application") turns the feature on; the
frontend reads it from GET /api/auth/config, so it is set in this one place.
"""
import os

from google.auth import exceptions as google_exceptions
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token


class GoogleAuthError(Exception):
    """A refused sign-in; `key` names its message under "google." in web_app/i18n."""
    def __init__(self, key: str, status_code: int):
        super().__init__(key)
        self.key = key
        self.status_code = status_code


def client_id() -> str | None:
    return (os.getenv("GOOGLE_CLIENT_ID") or "").strip() or None


def verify_credential(credential: str) -> dict:
    """
    Return {"sub", "email", "name"} from a valid ID token issued for this app.

    google-auth checks the signature, issuer, audience and expiry.

    Raises:
        GoogleAuthError: feature off, bad token, unverified email or Google unreachable.
    """
    audience = client_id()
    if not audience:
        raise GoogleAuthError("not_configured", 503)
    try:
        claims = id_token.verify_oauth2_token(
            credential, google_requests.Request(), audience, clock_skew_in_seconds=10)
    except google_exceptions.TransportError:
        raise GoogleAuthError("unreachable", 502)
    except (ValueError, google_exceptions.GoogleAuthError):
        raise GoogleAuthError("invalid", 401)
    if claims.get("email_verified") is not True or not claims.get("email"):
        raise GoogleAuthError("email_unverified", 403)
    return {"sub": claims["sub"], "email": claims["email"], "name": claims.get("name")}
