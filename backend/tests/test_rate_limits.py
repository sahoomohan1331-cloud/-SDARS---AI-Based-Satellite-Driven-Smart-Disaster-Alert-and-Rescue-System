import pytest
from fastapi.testclient import TestClient
from api.rate_limit import limiter
from api.server import app

client = TestClient(app)


@pytest.fixture
def _reset_limiter():
    limiter.reset()
    yield
    limiter.reset()


def test_autocomplete_rate_limit_triggers_429(_reset_limiter):
    """60/minute limit — send 65 rapid requests, expect at least one 429."""
    seen_429 = False
    for _ in range(65):
        resp = client.get("/api/autocomplete/test")
        if resp.status_code == 429:
            seen_429 = True
            assert "Rate limit exceeded" in resp.json().get("detail", "")
            break
    assert seen_429, "Rate limit did not trigger within 65 requests"


def _iter_api_routes(routes):
    """Yield routes from app.routes and FastAPI 0.141+ _IncludedRouter wrappers."""
    for r in routes:
        if getattr(r, "path", None) is not None:
            yield r
        orig = getattr(r, "original_router", None)
        if orig is not None:
            yield from _iter_api_routes(getattr(orig, "routes", ()))


def test_predict_route_has_rate_limit():
    """Structural check: /api/predict has a rate limit decorator applied."""
    predict_route = None
    for r in _iter_api_routes(app.routes):
        if getattr(r, "path", None) == "/api/predict":
            predict_route = r
            break
    assert predict_route is not None, "predict route missing"
    endpoint = getattr(predict_route, "endpoint", None)
    assert endpoint is not None
    assert hasattr(endpoint, "__wrapped__"), "rate limit decorator not applied to /api/predict"
