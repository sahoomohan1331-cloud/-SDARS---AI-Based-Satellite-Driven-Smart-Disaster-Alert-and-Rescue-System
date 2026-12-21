import builtins
import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient

from api import error_logging
from api.server import app

REPO_ROOT = Path(__file__).resolve().parents[2]
client = TestClient(app)


def test_request_id_generated_and_json_access_log_omits_query(caplog):
    with caplog.at_level(logging.INFO, logger="orion.access"):
        resp = client.get("/api/health?secret_query=SHOULD_NOT_LOG")
    assert resp.status_code == 200
    rid = resp.headers.get("X-Request-ID")
    assert rid and len(rid) >= 16

    access_records = [r for r in caplog.records if r.name == "orion.access"]
    assert access_records
    event = json.loads(access_records[-1].getMessage())
    assert event["event"] == "http_access"
    assert event["request_id"] == rid
    assert event["path"] == "/api/health"
    assert event["status_code"] == 200
    assert "SHOULD_NOT_LOG" not in access_records[-1].getMessage()


def test_request_id_echoes_safe_header_and_replaces_unsafe():
    r_ok = client.get("/api/health", headers={"X-Request-ID": "trace-abc_123"})
    assert r_ok.headers.get("X-Request-ID") == "trace-abc_123"

    r_bad = client.get("/api/health", headers={"X-Request-ID": "bad id; drop table"})
    assert r_bad.headers.get("X-Request-ID") != "bad id; drop table"
    assert len(r_bad.headers.get("X-Request-ID", "")) == 32


def test_optional_sentry_hook_disabled_when_unset(monkeypatch):
    monkeypatch.delenv("SENTRY_DSN", raising=False)
    assert error_logging.init_optional_sentry() is False


def test_optional_sentry_hook_handles_missing_sdk(monkeypatch):
    monkeypatch.setenv("SENTRY_DSN", "https://examplePublicKey@o0.ingest.sentry.io/0")
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "sentry_sdk":
            raise ImportError("No module named 'sentry_sdk'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert error_logging.init_optional_sentry() is False


def test_render_yaml_declares_required_production_env_vars():
    render_yaml = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    for key in (
        "JWT_SECRET",
        "ADMIN_EMAILS",
        "CORS_ORIGINS",
        "DATABASE_URL",
        "RETENTION_DAYS",
        "DEMO_MODE",
        "SENTRY_DSN",
    ):
        assert f"key: {key}" in render_yaml, f"missing {key} in render.yaml"
    assert 'value: "false"' in render_yaml
