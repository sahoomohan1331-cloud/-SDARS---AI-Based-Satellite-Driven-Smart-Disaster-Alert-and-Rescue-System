import os
import smtplib
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.advanced_alert_system import AdvancedAlertSystem, AlertSeverity  # noqa: E402
from services.email_service import EmailService  # noqa: E402


def _set_smtp_env(monkeypatch):
    monkeypatch.setenv("SMTP_SERVER", "smtp.test.local")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_EMAIL", "alerts@orion.local")
    monkeypatch.setenv("SMTP_PASSWORD", "test-app-password")


def test_alert_email_smtp_called(monkeypatch):
    """CI-safe: mocked SMTP -- verifies EmailService.send_alert sends via SMTP."""
    _set_smtp_env(monkeypatch)
    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp

    with patch("services.email_service.smtplib.SMTP", return_value=mock_smtp) as smtp_cls:
        EmailService.send_alert(
            to_email="recipient@example.com",
            zone_name="Puri Coastal Sector",
            risk_level="HIGH",
            details="Evacuate low-lying zone immediately.",
        )

    smtp_cls.assert_called_once_with("smtp.test.local", 587, timeout=5)
    mock_smtp.starttls.assert_called_once()
    mock_smtp.login.assert_called_once_with("alerts@orion.local", "test-app-password")
    mock_smtp.send_message.assert_called_once()


def test_alert_email_well_formed(monkeypatch):
    """Captured MIME message has Subject, From, To, plain text, and HTML parts."""
    _set_smtp_env(monkeypatch)
    captured = {}
    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    mock_smtp.send_message.side_effect = lambda msg: captured.setdefault("msg", msg)

    with patch("services.email_service.smtplib.SMTP", return_value=mock_smtp):
        EmailService.send_alert(
            to_email="recipient@example.com",
            zone_name="Bhubaneswar Sector 4",
            risk_level="HIGH",
            details="Flood water rising near embankment.",
        )

    msg = captured["msg"]
    assert msg["To"] == "recipient@example.com"
    assert msg["From"] == "alerts@orion.local"
    assert "HIGH" in msg["Subject"]
    assert "Bhubaneswar Sector 4" in msg["Subject"]

    parts = {part.get_content_type(): part.get_payload(decode=True).decode("utf-8") for part in msg.get_payload()}
    assert "text/plain" in parts
    assert "text/html" in parts
    assert "Flood water rising near embankment." in parts["text/plain"]
    assert "Bhubaneswar Sector 4" in parts["text/html"]


def test_advanced_alert_system_email_notification_sends_mime(monkeypatch):
    """CI-safe: verifies AdvancedAlertSystem._send_email_notification builds and sends MIME."""
    _set_smtp_env(monkeypatch)
    monkeypatch.setenv("ALERT_EMAIL_TO", "operator@example.com")

    system = AdvancedAlertSystem()
    system.smtp_server = "smtp.test.local"
    system.smtp_port = 587
    system.smtp_user = "alerts@orion.local"
    system.smtp_password = "test-app-password"
    system.user_preferences["default_user"]["email"] = "operator@example.com"

    alert = system.create_alert(
        prediction={
            "location_name": "Cuttack Riverfront",
            "latitude": 20.4625,
            "longitude": 85.8830,
            "overall_risk_level": "HIGH",
            "primary_threat": "flood",
            "flood": {
                "confidence": 0.88,
                "risk_level": "HIGH",
                "reasons": ["Discharge ratio exceeded threshold"],
            },
        },
        severity_override=AlertSeverity.HIGH,
    )

    captured = []
    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    mock_smtp.send_message.side_effect = lambda msg: captured.append(msg)

    with patch("services.advanced_alert_system.smtplib.SMTP", return_value=mock_smtp):
        system._send_email_notification(alert)

    assert len(captured) == 1
    msg = captured[0]
    assert msg["To"] == "operator@example.com"
    assert "Cuttack Riverfront" in msg["Subject"] or "FLOOD" in msg["Subject"].upper()
    parts = {part.get_content_type(): part.get_payload(decode=True).decode("utf-8") for part in msg.get_payload()}
    assert "text/plain" in parts
    assert "text/html" in parts
    assert "Cuttack Riverfront" in parts["text/plain"]
    assert "Discharge ratio exceeded threshold" in parts["text/plain"]


@pytest.mark.skipif(
    os.getenv("MAILHOG_ENABLED") != "true",
    reason="set MAILHOG_ENABLED=true with MailHog running on 127.0.0.1:1025 / :8025",
)
def test_mailhog_captures_alert_email():
    """Optional integration test against local MailHog SMTP sink."""
    from email.mime.text import MIMEText
    import requests

    msg = MIMEText("ORION MailHog E2E test body", "plain")
    msg["Subject"] = "ORION MailHog E2E Test"
    msg["From"] = "alerts@orion.local"
    msg["To"] = "mailhog@orion.local"

    with smtplib.SMTP("127.0.0.1", 1025, timeout=5) as server:
        server.send_message(msg)

    resp = requests.get("http://localhost:8025/api/v2/messages", timeout=5)
    assert resp.status_code == 200
    items = resp.json().get("items", [])
    assert any(
        "ORION MailHog E2E Test" in (item.get("Content", {}).get("Headers", {}).get("Subject", []))
        for item in items
    )


def test_smtp_skips_tls_for_localhost(monkeypatch):
    """MailHog (127.0.0.1:1025) -> no starttls, no login; send_message still called (both paths)."""
    monkeypatch.setenv("SMTP_SERVER", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.delenv("SMTP_EMAIL", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)

    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    with patch("services.email_service.smtplib.SMTP", return_value=mock_server) as smtp_cls:
        EmailService._send_email(
            "mailhog@orion.local", "Local Test", "Plain body", "<p>HTML body</p>"
        )
    smtp_cls.assert_called_once_with("127.0.0.1", 1025, timeout=5)
    assert not mock_server.starttls.called, "starttls must be skipped for localhost"
    assert not mock_server.login.called, "login must be skipped for localhost"
    assert mock_server.send_message.called

    # Second SMTP path: AdvancedAlertSystem
    system = AdvancedAlertSystem()
    system.smtp_server = "localhost"
    system.smtp_port = 1025
    system.smtp_user = ""
    system.smtp_password = ""
    system.user_preferences["default_user"]["email"] = "mailhog@orion.local"
    alert = system.create_alert(
        prediction={
            "location_name": "Local Sink Sector",
            "latitude": 20.3,
            "longitude": 85.8,
            "overall_risk_level": "HIGH",
            "primary_threat": "flood",
            "flood": {"confidence": 0.85, "risk_level": "HIGH", "reasons": ["Local check"]},
        },
        severity_override=AlertSeverity.HIGH,
    )
    mock_server2 = MagicMock()
    mock_server2.__enter__.return_value = mock_server2
    with patch("services.advanced_alert_system.smtplib.SMTP", return_value=mock_server2):
        system._send_email_notification(alert)
    assert not mock_server2.starttls.called, "starttls must be skipped for localhost"
    assert not mock_server2.login.called, "login must be skipped for localhost"
    assert mock_server2.send_message.called


def test_smtp_uses_tls_for_real_provider(monkeypatch):
    """Production provider (smtp.gmail.com) -> starttls + login still called."""
    monkeypatch.setenv("SMTP_SERVER", "smtp.gmail.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_EMAIL", "alerts@orion.local")
    monkeypatch.setenv("SMTP_PASSWORD", "test-app-password")

    mock_server = MagicMock()
    mock_server.__enter__.return_value = mock_server
    with patch("services.email_service.smtplib.SMTP", return_value=mock_server) as smtp_cls:
        EmailService._send_email(
            "recipient@example.com", "Prod Test", "Plain body", "<p>HTML body</p>"
        )
    smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=5)
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("alerts@orion.local", "test-app-password")
    mock_server.send_message.assert_called_once()
