import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.email_service import EmailService  # noqa: E402


@pytest.mark.skipif(
    os.getenv("REAL_SMTP_E2E") != "true",
    reason="set REAL_SMTP_E2E=true + TEST_EMAIL_INBOX to run",
)
def test_real_smtp_round_trip():
    """Send a real test alert email to TEST_EMAIL_INBOX via configured SMTP.

    Human verifies receipt at the controlled inbox (provider-specific IMAP
    automation is intentionally avoided).
    """
    inbox = os.getenv("TEST_EMAIL_INBOX", "").strip()
    assert inbox and "@" in inbox, "TEST_EMAIL_INBOX must be set to a controlled email address"
    assert EmailService.is_configured(), "SMTP credentials must be configured in env"

    EmailService.send_alert(
        to_email=inbox,
        zone_name="ORION E2E Test Sector",
        risk_level="HIGH",
        details="Automated REAL_SMTP_E2E verification alert — safe to ignore.",
    )
