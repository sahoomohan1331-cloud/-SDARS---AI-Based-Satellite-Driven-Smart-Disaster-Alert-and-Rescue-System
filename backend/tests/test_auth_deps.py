import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api.server import app
from db.database import Base, get_db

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
    yield
    app.dependency_overrides.clear()
    test_engine.dispose()


PROTECTED_POSTS = [
    ("/api/settings/update", {"key": "x", "value": "y"}),
    ("/api/crowd/verify/999999", {"action": "verify"}),
    (
        "/api/command/dispatch",
        {
            "action_type": "TEST",
            "target_zone": "TEST",
            "latitude": 20.0,
            "longitude": 85.0,
        },
    ),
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
    ("/api/alerts/test", {}),
]


@pytest.mark.parametrize("path,payload", PROTECTED_POSTS)
def test_protected_route_requires_auth(path, payload):
    resp = client.post(path, json=payload)
    assert resp.status_code == 401, f"{path} did not return 401 without token"
    assert (
        "Authorization" in resp.json().get("detail", "")
        or "token" in resp.json().get("detail", "").lower()
    )


@pytest.mark.parametrize("path,payload", PROTECTED_POSTS)
def test_protected_route_accepts_valid_token(path, payload, operator_headers):
    resp = client.post(path, json=payload, headers=operator_headers)
    assert resp.status_code != 401, f"{path} rejected a valid token"
    assert resp.status_code < 500, f"{path} returned 5xx: {resp.text}"


def test_auth_verify_issues_usable_jwt(monkeypatch):
    """End-to-end check: /api/auth/verify issues an HS256 JWT accepted by protected routes."""
    monkeypatch.setenv("DEMO_MODE", "true")
    login_resp = client.post("/api/auth/login", json={"email": "operator@orion.local"})
    assert login_resp.status_code == 200
    verify_resp = client.post(
        "/api/auth/verify",
        json={"email": "operator@orion.local", "otp": "123456"},
    )
    assert verify_resp.status_code == 200
    vdata = verify_resp.json()
    assert vdata.get("token_type") == "bearer"
    assert vdata.get("expires_in") == 1800
    assert vdata.get("access_token")

    headers = {"Authorization": f"Bearer {vdata['access_token']}"}
    cmd_resp = client.post(
        "/api/command/dispatch",
        json={
            "action_type": "TEST",
            "target_zone": "JWT-E2E",
            "latitude": 20.0,
            "longitude": 85.0,
        },
        headers=headers,
    )
    assert cmd_resp.status_code == 200
