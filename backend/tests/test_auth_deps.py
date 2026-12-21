import os
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.server import app
from db.database import AuditLog, Base, Zone, get_db

client = TestClient(app)


@pytest.fixture(autouse=True)
def _isolated_auth_test_env(tmp_path, monkeypatch):
    """Isolate SQLite writes and stub background SMTP dispatch during auth tests."""
    db_path = tmp_path / "test_auth_deps.db"
    test_engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    def _override_get_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(
        "api.server.advanced_alert_system._send_notifications",
        lambda *_args, **_kwargs: None,
    )
    yield TestingSession
    app.dependency_overrides.clear()
    test_engine.dispose()


def _make_headers(sub: str, email: str, role: str) -> dict:
    payload = {
        "sub": sub,
        "email": email,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


ADMIN_POSTS = [
    ("/api/settings/update", {"smtp_server": "smtp.example.com"}),
    ("/api/monitor/start", {}),
    (
        "/api/command/dispatch",
        {
            "action_type": "TEST",
            "target_zone": "TEST",
            "latitude": 20.0,
            "longitude": 85.0,
        },
    ),
    ("/api/alerts/test", {}),
]

OPERATOR_POSTS = [
    ("/api/crowd/verify/999999", {"action": "verify"}),
    (
        "/api/zones/create",
        {
            "name": "TEST-ZONE",
            "coordinates": [[20.0, 85.0], [20.1, 85.1], [20.0, 85.1]],
            "severity_threshold": "HIGH",
            "notification_channels": ["dashboard"],
            "recipient_emails": [],
        },
    ),
    (
        "/api/roads/report_block",
        {
            "road_name": "TEST-RD",
            "latitude": 20.0,
            "longitude": 85.0,
            "description": "test blockage",
        },
    ),
    (
        "/api/alerts/create",
        {"prediction_data": {"overall_risk_level": "HIGH"}},
    ),
    (
        "/api/alerts/acknowledge",
        {"alert_id": "nonexistent-alert-id"},
    ),
    (
        "/api/auth/subscribe",
        {"email": "test@example.com", "zone_name": "TEST-ZONE"},
    ),
    (
        "/api/gauges/simulate_reading",
        {"station_id": 999999, "delta_meters": 0.4},
    ),
    (
        "/api/resources/allocate",
        {
            "target_latitude": 20.2961,
            "target_longitude": 85.8245,
            "disaster_type": "flood",
            "severity": "HIGH",
        },
    ),
]

ALL_PROTECTED_POSTS = ADMIN_POSTS + OPERATOR_POSTS


@pytest.mark.parametrize("path,payload", ALL_PROTECTED_POSTS)
def test_protected_route_requires_auth(path, payload):
    resp = client.post(path, json=payload)
    assert resp.status_code == 401, f"{path} did not return 401 without token"
    assert (
        "Authorization" in resp.json().get("detail", "")
        or "token" in resp.json().get("detail", "").lower()
    )


@pytest.mark.parametrize("path,payload", OPERATOR_POSTS)
def test_operator_route_accepts_operator_token(path, payload, operator_headers):
    resp = client.post(path, json=payload, headers=operator_headers)
    assert resp.status_code not in (401, 403), f"{path} rejected a valid operator token"
    assert resp.status_code < 500, f"{path} returned 5xx: {resp.text}"


@pytest.mark.parametrize("path,payload", ADMIN_POSTS)
def test_require_admin_rejects_operator(path, payload, operator_headers, _isolated_auth_test_env):
    """Operator role must get 403 on all 4 admin-only routes and log admin.denied."""
    resp = client.post(path, json=payload, headers=operator_headers)
    assert resp.status_code == 403, f"{path} allowed operator (got {resp.status_code})"
    db = _isolated_auth_test_env()
    try:
        denied = (
            db.query(AuditLog)
            .filter(AuditLog.action == "admin.denied", AuditLog.target_id == path)
            .all()
        )
        assert len(denied) == 1
        assert denied[0].status == "denied"
    finally:
        db.close()


@pytest.mark.parametrize("path,payload", ADMIN_POSTS)
def test_require_admin_accepts_admin(path, payload, admin_headers):
    """Admin role should pass all 4 admin-only routes."""
    resp = client.post(path, json=payload, headers=admin_headers)
    assert resp.status_code not in (401, 403), f"{path} rejected admin token"
    assert resp.status_code < 500, f"{path} returned 5xx: {resp.text}"


def test_auth_verify_issues_role_from_admin_emails(monkeypatch):
    """OTP-verified email gets operator by default; ADMIN_EMAILS grants admin."""
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("ADMIN_EMAILS", "Boss@Orion.Local, other@orion.local")

    # Regular verified user -> operator
    assert client.post("/api/auth/login", json={"email": "operator@orion.local"}).status_code == 200
    v_op = client.post(
        "/api/auth/verify",
        json={"email": "operator@orion.local", "otp": "123456"},
    ).json()
    assert v_op.get("token_type") == "bearer"
    assert v_op.get("expires_in") == 1800
    op_hdr = {"Authorization": f"Bearer {v_op['access_token']}"}
    assert (
        client.post(
            "/api/zones/create",
            json={
                "name": "JWT-OP-ZONE",
                "coordinates": [[20.0, 85.0], [20.1, 85.1], [20.0, 85.1]],
                "severity_threshold": "HIGH",
                "notification_channels": ["dashboard"],
                "recipient_emails": [],
            },
            headers=op_hdr,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/command/dispatch",
            json={"action_type": "TEST", "target_zone": "Z", "latitude": 20.0, "longitude": 85.0},
            headers=op_hdr,
        ).status_code
        == 403
    )

    # Email in ADMIN_EMAILS (case-insensitive) -> admin
    assert client.post("/api/auth/login", json={"email": "boss@orion.local"}).status_code == 200
    v_adm = client.post(
        "/api/auth/verify",
        json={"email": "boss@orion.local", "otp": "123456"},
    ).json()
    adm_hdr = {"Authorization": f"Bearer {v_adm['access_token']}"}
    assert (
        client.post(
            "/api/command/dispatch",
            json={"action_type": "TEST", "target_zone": "JWT-E2E", "latitude": 20.0, "longitude": 85.0},
            headers=adm_hdr,
        ).status_code
        == 200
    )


def test_delete_zone_requires_auth():
    resp = client.delete("/api/zones/999999")
    assert resp.status_code == 401


def test_zone_ownership_and_email_stripping(operator_headers, admin_headers, _isolated_auth_test_env):
    """GET /api/zones strips emails for non-owners; DELETE requires owner or admin."""
    # Operator 1 creates a zone with a private email (stub verification SMTP)
    db = _isolated_auth_test_env()
    z = Zone(
        name="OWNER-ZONE",
        coordinates=[[20.0, 85.0], [20.1, 85.1], [20.0, 85.1]],
        severity_threshold="HIGH",
        notification_channels=["email"],
        recipient_emails=["secret@example.com"],
        owner_id=1,
        is_active=1,
    )
    legacy = Zone(
        name="LEGACY-ZONE",
        coordinates=[[21.0, 86.0], [21.1, 86.1], [21.0, 86.1]],
        severity_threshold="HIGH",
        notification_channels=["email"],
        recipient_emails=["legacy@example.com"],
        owner_id=None,
        is_active=1,
    )
    db.add_all([z, legacy])
    db.commit()
    db.refresh(z)
    db.refresh(legacy)
    zid, lid = z.id, legacy.id
    db.close()

    other_op = _make_headers("2", "other@example.com", "operator")

    # Unauthenticated GET strips recipient_emails
    unauth = client.get("/api/zones").json()["zones"]
    for item in unauth:
        assert item["recipient_emails"] == []

    # Other operator GET strips recipient_emails
    other_view = {item["zone_id"]: item for item in client.get("/api/zones", headers=other_op).json()["zones"]}
    assert other_view[zid]["recipient_emails"] == []
    assert other_view[lid]["recipient_emails"] == []

    # Owner GET sees own zone emails, not legacy emails
    owner_view = {item["zone_id"]: item for item in client.get("/api/zones", headers=operator_headers).json()["zones"]}
    assert owner_view[zid]["recipient_emails"] == ["secret@example.com"]
    assert owner_view[lid]["recipient_emails"] == []

    # Admin GET sees all emails
    admin_view = {item["zone_id"]: item for item in client.get("/api/zones", headers=admin_headers).json()["zones"]}
    assert admin_view[zid]["recipient_emails"] == ["secret@example.com"]
    assert admin_view[lid]["recipient_emails"] == ["legacy@example.com"]

    # Non-owner cannot delete owned zone or legacy NULL-owner zone
    assert client.delete(f"/api/zones/{zid}", headers=other_op).status_code == 403
    assert client.delete(f"/api/zones/{lid}", headers=operator_headers).status_code == 403

    # Owner can delete own zone; admin can delete legacy zone
    assert client.delete(f"/api/zones/{zid}", headers=operator_headers).status_code == 200
    assert client.delete(f"/api/zones/{lid}", headers=admin_headers).status_code == 200


def test_get_zones_strips_emails_for_non_owner():
    """GET /api/zones without auth -> recipient_emails must be [] for each zone."""
    resp = client.get("/api/zones")
    assert resp.status_code == 200
    for zone in resp.json()["zones"]:
        assert zone.get("recipient_emails") in (None, [])


def test_audit_log_records_admin_action_and_redacts_secrets(admin_headers, _isolated_auth_test_env):
    """Admin actions write audit_log rows; smtp_password DB writes are rejected without storing values."""
    db = _isolated_auth_test_env()
    before = db.query(AuditLog).count()
    db.close()

    resp = client.post("/api/monitor/start", headers=admin_headers)
    assert resp.status_code == 200

    secret_val = "SUPER_SECRET_SMTP_PW_12345"
    resp_rej = client.post(
        "/api/settings/update",
        json={"smtp_server": "smtp.example.com", "smtp_password": secret_val},
        headers=admin_headers,
    )
    assert resp_rej.status_code == 400

    resp2 = client.post(
        "/api/settings/update",
        json={"smtp_server": "smtp.example.com"},
        headers=admin_headers,
    )
    assert resp2.status_code == 200

    db = _isolated_auth_test_env()
    try:
        rows = db.query(AuditLog).all()
        assert len(rows) >= before + 3
        rej_rows = [r for r in rows if r.action == "settings.update.rejected"]
        assert len(rej_rows) == 1
        assert secret_val not in str(rej_rows[0].details)
        settings_rows = [r for r in rows if r.action == "settings.update"]
        assert len(settings_rows) == 1
        assert set(settings_rows[0].details["keys_updated"]) == {"smtp_server"}
    finally:
        db.close()


def test_subscribe_blocks_other_users_email(operator_headers):
    resp = client.post(
        "/api/auth/subscribe",
        json={"email": "victim@example.com", "zone_name": "Z1"},
        headers=operator_headers,
    )
    assert resp.status_code == 403


def test_get_settings_requires_auth():
    resp = client.get("/api/settings")
    assert resp.status_code == 401


def test_get_settings_redacts_smtp_password(admin_headers, operator_headers, monkeypatch):
    sentinel = "SECRET_SMTP_PASSWORD_SENTINEL_XYZ"
    monkeypatch.setenv("SMTP_PASSWORD", sentinel)

    # Attempting to store smtp_password in DB must be rejected
    r_reject = client.post(
        "/api/settings/update",
        json={"smtp_server": "smtp.gmail.com", "smtp_password": sentinel},
        headers=admin_headers,
    )
    assert r_reject.status_code == 400

    r = client.post(
        "/api/settings/update",
        json={"smtp_server": "smtp.gmail.com", "smtp_password": ""},
        headers=admin_headers,
    )
    assert r.status_code == 200

    # Operator GET -> 200, secret redacted + configured flag from env
    r2 = client.get("/api/settings", headers=operator_headers)
    assert r2.status_code == 200
    assert sentinel not in r2.text, "smtp_password leaked to operator"
    data = r2.json()
    assert data.get("smtp_password") == "***"
    assert data.get("smtp_password_configured") is True
    assert data.get("smtp_server") == "smtp.gmail.com"

    # Admin GET -> still redacted (env-only secret)
    r3 = client.get("/api/settings", headers=admin_headers)
    assert r3.status_code == 200
    assert sentinel not in r3.text, "smtp_password leaked to admin"
    assert r3.json().get("smtp_password") == "***"
    assert r3.json().get("smtp_password_configured") is True

    monkeypatch.delenv("SMTP_PASSWORD", raising=False)
    r4 = client.get("/api/settings", headers=admin_headers)
    assert r4.status_code == 200
    assert r4.json().get("smtp_password_configured") is False


def test_get_settings_redacts_alert_email_to_for_operator(admin_headers, operator_headers):
    sentinel_email = "sentinel_recipient@example.invalid"
    r_put = client.post(
        "/api/settings/update",
        json={"alert_email_to": sentinel_email},
        headers=admin_headers,
    )
    assert r_put.status_code == 200

    r = client.get("/api/settings", headers=operator_headers)
    assert r.status_code == 200
    assert sentinel_email not in r.text
    assert r.json().get("alert_email_to") == "***"
    assert r.json().get("alert_email_to_configured") is True

    r2 = client.get("/api/settings", headers=admin_headers)
    assert r2.status_code == 200
    assert r2.json().get("alert_email_to") == sentinel_email
