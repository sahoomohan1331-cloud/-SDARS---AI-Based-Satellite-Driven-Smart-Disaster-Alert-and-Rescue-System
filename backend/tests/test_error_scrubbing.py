import logging
import pathlib
import re
from unittest.mock import patch

from fastapi.testclient import TestClient
from api.server import app

client = TestClient(app, raise_server_exceptions=False)

# Sensitive substrings that must NOT appear in 500 response bodies
SENSITIVE_PATTERNS = [
    "Traceback",
    "sqlalchemy",
    "sqlite3",
    "__file__",
    "/backend/",
    ".py",
]


def _assert_clean(body: str):
    for pat in SENSITIVE_PATTERNS:
        assert pat not in body, f"Response leaked {pat!r}: {body[:200]}"


def test_predict_500_does_not_leak_exception(caplog):
    """Force prediction handler to raise a sensitive exception; verify scrubbed 500 and server log."""
    caplog.set_level(logging.ERROR, logger="orion.errors")
    sentinel = "SECRET_SENTINEL_SQL_ERROR_XYZ sqlite3 sqlalchemy /backend/api/prediction_routes.py"
    with patch(
        "api.prediction_routes.geocode_city",
        side_effect=RuntimeError(sentinel),
    ):
        resp = client.post("/api/predict", json={"name": "test"})

    assert resp.status_code == 500
    body = resp.text
    assert "SECRET_SENTINEL_SQL_ERROR_XYZ" not in body
    assert resp.json().get("detail") == "Prediction error"
    _assert_clean(body)
    assert "SECRET_SENTINEL_SQL_ERROR_XYZ" in caplog.text


def test_alerts_test_500_does_not_leak_exception(operator_headers, caplog):
    """Force a server.py protected handler to raise; verify scrubbed 500 and server log."""
    caplog.set_level(logging.ERROR, logger="orion.errors")
    sentinel = "DB_ERROR_SENTINEL_ABC Traceback sqlite3 /backend/api/server.py"
    with patch(
        "api.server.advanced_alert_system.create_alert",
        side_effect=RuntimeError(sentinel),
    ):
        resp = client.post("/api/alerts/test", json={}, headers=operator_headers)

    assert resp.status_code == 500
    body = resp.text
    assert "DB_ERROR_SENTINEL_ABC" not in body
    assert resp.json().get("detail") == "Test alert error"
    _assert_clean(body)
    assert "DB_ERROR_SENTINEL_ABC" in caplog.text


def test_no_str_e_in_error_responses():
    """Structural check: no api/*.py file exposes exception text via detail=."""
    pattern = re.compile(
        r'detail\s*=\s*(?:f?["\'][^\n]*?(?:str\((?:e|exc|err)\)|\{(?:e|exc|err)(?:![rs])?\})|str\((?:e|exc|err)\))'
    )
    api_dir = pathlib.Path(__file__).resolve().parent.parent / "api"
    for p in api_dir.glob("*.py"):
        text = p.read_text(encoding="utf-8")
        matches = pattern.findall(text)
        assert not matches, f"{p.name} still contains detail with exception text: {matches}"
