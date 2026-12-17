from fastapi.testclient import TestClient
from api.server import app

client = TestClient(app)


def test_evil_origin_not_allowed():
    resp = client.get(
        "/api/health",
        headers={"Origin": "https://evil.example.com"},
    )
    # Evil origin should NOT get access-control-allow-origin back
    assert "access-control-allow-origin" not in {
        k.lower(): v for k, v in resp.headers.items()
    }


def test_localhost_origin_allowed():
    resp = client.get(
        "/api/health",
        headers={"Origin": "http://localhost:5500"},
    )
    headers_lower = {k.lower(): v for k, v in resp.headers.items()}
    assert headers_lower.get("access-control-allow-origin") == "http://localhost:5500"
