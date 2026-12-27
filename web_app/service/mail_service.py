"""
service/mail_service.py
------------------------
Sends plain-text mail through any SMTP provider.

Configuration (mail is off until SMTP_HOST and MAIL_FROM are set):
  SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD
  SMTP_SECURITY   "starttls" (default), "ssl" (port 465) or "none" (local test server)
  MAIL_FROM       sender, e.g. "Yi Chinese <no-reply@example.com>"
"""
import os
import smtplib
import ssl
from email.message import EmailMessage

TIMEOUT_SECONDS = 15


class MailError(Exception):
    """The mail could not be handed to the SMTP server."""


def is_configured() -> bool:
    return bool(os.getenv("SMTP_HOST") and os.getenv("MAIL_FROM"))


def send_mail(to: str, subject: str, text: str) -> None:
    """Send one message. Raises MailError on any failure."""
    if not is_configured():
        raise MailError("SMTP is not configured.")

    security = os.getenv("SMTP_SECURITY", "starttls").lower()
    try:
        message = EmailMessage()
        message["From"] = os.environ["MAIL_FROM"]
        message["To"] = to
        message["Subject"] = subject
        message.set_content(text)

        host, port = os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT") or 587)
        if security == "ssl":
            server = smtplib.SMTP_SSL(
                host, port, timeout=TIMEOUT_SECONDS, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, timeout=TIMEOUT_SECONDS)
        with server:
            if security == "starttls":
                server.starttls(context=ssl.create_default_context())
            if os.getenv("SMTP_USER"):
                server.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
            server.send_message(message)
    except (OSError, ValueError, smtplib.SMTPException) as exc:
        raise MailError(str(exc)) from exc
