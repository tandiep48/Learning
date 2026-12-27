import os
import smtplib
import sys
from unittest.mock import MagicMock

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from service import mail_service


@pytest.fixture
def smtp(monkeypatch):
    for name in ("SMTP_PORT", "SMTP_SECURITY", "SMTP_USER", "SMTP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("MAIL_FROM", "Yi Chinese <no-reply@example.com>")
    server = MagicMock()
    monkeypatch.setattr(mail_service.smtplib, "SMTP", MagicMock(return_value=server))
    return server


def test_off_until_configured(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.delenv("MAIL_FROM", raising=False)
    assert not mail_service.is_configured()
    with pytest.raises(mail_service.MailError):
        mail_service.send_mail("a@example.com", "s", "t")


def test_encrypts_before_signing_in(smtp, monkeypatch):
    monkeypatch.setenv("SMTP_USER", "user")
    mail_service.send_mail("a@example.com", "Mã xác minh", "Mã: 123456")
    calls = [name for name, *_ in smtp.method_calls]
    assert calls.index("starttls") < calls.index("login") < calls.index("send_message")
    message = smtp.send_message.call_args.args[0]
    assert message["To"] == "a@example.com" and "123456" in message.get_content()


@pytest.mark.parametrize("error", [OSError("refused"), smtplib.SMTPAuthenticationError(535, b"no")])
def test_failures_become_mail_errors(smtp, error):
    smtp.send_message.side_effect = error
    with pytest.raises(mail_service.MailError):
        mail_service.send_mail("a@example.com", "s", "t")


def test_header_injection_is_refused(smtp):
    with pytest.raises(mail_service.MailError):
        mail_service.send_mail("a@example.com\nBcc: b@example.com", "s", "t")
    smtp.send_message.assert_not_called()
