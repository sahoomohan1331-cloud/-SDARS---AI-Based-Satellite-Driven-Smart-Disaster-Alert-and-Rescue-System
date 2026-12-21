import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import sachet_service  # noqa: E402


def _make_cap_xml(
    identifier="12345",
    sender="CWC",
    event="Flood",
    severity="Moderate",
    status="Actual",
    msg_type="Alert",
    expires_iso=None,
    headline="River Jalaka at Mathani Road Bridge in Balasore district of Odisha",
    area_desc="Balasore, Odisha",
    polygon=None,
):
    if expires_iso is None:
        expires_iso = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    poly_xml = f"<cap:polygon>{polygon}</cap:polygon>" if polygon else ""
    return f"""<cap:alert xmlns:cap="urn:oasis:names:tc:emergency:cap:1.2">
<cap:identifier>IN-{identifier}</cap:identifier>
<cap:sender>{sender}</cap:sender>
<cap:sent>2026-12-19T12:00:00+05:30</cap:sent>
<cap:status>{status}</cap:status>
<cap:msgType>{msg_type}</cap:msgType>
<cap:info>
<cap:event>{event}</cap:event>
<cap:urgency>Future</cap:urgency>
<cap:severity>{severity}</cap:severity>
<cap:certainty>Likely</cap:certainty>
<cap:expires>{expires_iso}</cap:expires>
<cap:headline>{headline}</cap:headline>
<cap:description>Official test CAP warning.</cap:description>
<cap:instruction>Follow local authority advisories.</cap:instruction>
<cap:area>
<cap:areaDesc>{area_desc}</cap:areaDesc>
{poly_xml}
</cap:area>
</cap:info>
</cap:alert>""".encode("utf-8")


def test_parse_sachet_feed_identifiers_deduplicates_and_limits():
    html = """
    <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=111">A</a>
    <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=111">Dup</a>
    <a href="https://evil.example/FetchXMLFile?identifier=abc">Bad</a>
    <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=222">B</a>
    <a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=333">C</a>
    """
    assert sachet_service.parse_sachet_feed_identifiers(html, limit=2) == ["111", "222"]


def test_parse_cap_alert_xml_and_rejects_dtd():
    xml = _make_cap_xml(event="Thunderstorm with Lightning", headline="Lightning warning for Puri")
    parsed = sachet_service.parse_cap_alert_xml(xml)
    assert parsed is not None
    assert parsed["sender"] == "CWC"
    assert "lightning" in parsed["hazards"]
    assert parsed["area_desc"] == "Balasore, Odisha"

    dtd = b'<!DOCTYPE foo [<!ENTITY xxe "bad">]><cap:alert/>'
    assert sachet_service.parse_cap_alert_xml(dtd) is None


def test_is_alert_active_filters_expired_cancelled_and_non_actual():
    now = datetime.now(timezone.utc)
    active = sachet_service.parse_cap_alert_xml(
        _make_cap_xml(expires_iso=(now + timedelta(hours=2)).isoformat())
    )
    expired = sachet_service.parse_cap_alert_xml(
        _make_cap_xml(expires_iso=(now - timedelta(minutes=1)).isoformat())
    )
    cancelled = sachet_service.parse_cap_alert_xml(_make_cap_xml(msg_type="Cancel"))
    test_msg = sachet_service.parse_cap_alert_xml(_make_cap_xml(status="Test"))
    missing_exp = sachet_service.parse_cap_alert_xml(_make_cap_xml(expires_iso=""))

    assert sachet_service.is_alert_active(active, now_utc=now) is True
    assert sachet_service.is_alert_active(expired, now_utc=now) is False
    assert sachet_service.is_alert_active(cancelled, now_utc=now) is False
    assert sachet_service.is_alert_active(test_msg, now_utc=now) is False
    assert sachet_service.is_alert_active(missing_exp, now_utc=now) is False


def test_match_alerts_polygon_and_area_text_no_false_city_match():
    balasore = sachet_service.parse_cap_alert_xml(
        _make_cap_xml(area_desc="Balasore, Odisha", headline="Flood in Balasore")
    )
    poly_alert = sachet_service.parse_cap_alert_xml(
        _make_cap_xml(
            event="Heat Wave",
            area_desc="Coastal Zone",
            headline="Heat Wave Warning",
            polygon="20.0,85.5 20.0,86.1 20.6,86.1 20.6,85.5 20.0,85.5",
        )
    )
    # Bhubaneswar should NOT match Balasore text alert, but SHOULD match the polygon alert
    matches = sachet_service.match_alerts_for_location(
        [balasore, poly_alert], lat=20.2961, lon=85.8245, location_name="Bhubaneswar, Odisha"
    )
    assert len(matches) == 1
    assert matches[0]["match_type"] == "polygon"
    assert "heatwave" in matches[0]["hazards"]


def test_outside_india_returns_outside_coverage():
    res = asyncio.run(
        sachet_service.get_official_alerts_for_location(lat=51.5074, lon=-0.1278, location_name="London")
    )
    assert res["status"] == "outside_coverage"
    assert res["coverage"] == "outside_india"
    assert res["matched_alerts"] == []


def test_get_cached_sachet_alerts_filters_expired_and_reuses_etag(monkeypatch):
    sachet_service._SACHET_CACHE.clear()
    sachet_service._XML_CACHE.clear()
    calls = []

    now = datetime.now(timezone.utc)
    html_feed = (
        '<a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=1001">1</a>'
        '<a href="https://sachet.ndma.gov.in/cap_public_website/FetchXMLFile?identifier=1002">2</a>'
    )
    active_xml = _make_cap_xml(
        identifier="1001",
        event="Heat Wave",
        area_desc="Bhubaneswar, Khordha, Odisha",
        headline="Heat Wave in Bhubaneswar",
        expires_iso=(now + timedelta(hours=4)).isoformat(),
    )
    expired_xml = _make_cap_xml(
        identifier="1002",
        event="Flood",
        area_desc="Balasore, Odisha",
        expires_iso=(now - timedelta(hours=2)).isoformat(),
    )

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls.append((url, dict(headers or {})))
            resp = MagicMock()
            if "rss_odisha.xml" in url:
                resp.status_code = 200
                resp.text = html_feed
                return resp
            if "identifier=1001" in url:
                if (headers or {}).get("If-None-Match") == '"etag-1001"':
                    resp.status_code = 304
                    resp.content = b""
                    resp.headers = {"ETag": '"etag-1001"'}
                    return resp
                resp.status_code = 200
                resp.content = active_xml
                resp.headers = {"ETag": '"etag-1001"'}
                return resp
            if "identifier=1002" in url:
                resp.status_code = 200
                resp.content = expired_xml
                resp.headers = {"ETag": '"etag-1002"'}
                return resp
            resp.status_code = 404
            return resp

    monkeypatch.setattr(sachet_service.httpx, "AsyncClient", _FakeAsyncClient)

    res = asyncio.run(
        sachet_service.get_official_alerts_for_location(20.2961, 85.8245, "Bhubaneswar", timeout=3.0)
    )
    assert res["status"] == "ok"
    assert res["active_alert_count"] == 1
    assert res["expired_omitted"] == 1
    assert len(res["matched_alerts"]) == 1
    assert res["matched_alerts"][0]["event"] == "Heat Wave"

    # Force TTL expiration independent of host uptime (time.monotonic() can be < 600s in CI VMs)
    sachet_service._SACHET_CACHE["odisha"]["fetched_at"] -= (
        sachet_service.SACHET_CACHE_TTL_SECONDS + 1.0
    )
    res2 = asyncio.run(
        sachet_service.get_official_alerts_for_location(20.2961, 85.8245, "Bhubaneswar", timeout=3.0)
    )
    assert res2["status"] == "ok"
    assert res2["active_alert_count"] == 1
    assert any(hdrs.get("If-None-Match") == '"etag-1001"' for _, hdrs in calls)


def test_official_alerts_endpoint_and_predict_attach(monkeypatch):
    from api import prediction_routes
    from api.server import app

    fake_summary = {
        "source": "NDMA SACHET (CAP v1.2)",
        "coverage": "odisha",
        "status": "ok",
        "active_alert_count": 1,
        "expired_omitted": 0,
        "matched_alerts": [{"identifier": "IN-1", "event": "Heat Wave", "hazards": ["heatwave"]}],
    }

    async def _fake_alerts(*args, **kwargs):
        return fake_summary

    async def _fake_cyclone(*args, **kwargs):
        return None

    import pandas as pd

    monkeypatch.setattr(prediction_routes, "get_official_alerts_for_location", _fake_alerts)
    monkeypatch.setattr(prediction_routes, "get_cyclone_summary_for_location", _fake_cyclone)
    monkeypatch.setattr(
        prediction_routes.weather_collector,
        "get_current_weather",
        lambda *a, **kw: {
            "temperature": 29.0,
            "humidity": 65.0,
            "pressure": 1011.0,
            "wind_speed": 10.0,
            "wind_gusts": 14.0,
            "soil_moisture": 0.25,
            "elevation": 44.0,
            "cape": 0.0,
            "lifted_index": 8.0,
            "convective_inhibition": 0.0,
            "weather_condition": "Clear",
            "location": {"lat": 20.2961, "lon": 85.8245},
            "source": "TestMock",
        },
    )
    monkeypatch.setattr(
        prediction_routes.weather_collector,
        "get_historical_weather",
        lambda *a, **kw: pd.DataFrame(),
    )
    monkeypatch.setattr(
        prediction_routes.satellite_collector,
        "get_nasa_firms_data",
        lambda *a, **kw: [],
    )
    monkeypatch.setattr(
        prediction_routes.satellite_collector,
        "get_real_satellite_data",
        lambda *a, **kw: {"source": "TestMock", "indices": {"ndvi": None, "ndwi": None}},
    )
    monkeypatch.setattr(
        prediction_routes.real_shelter_finder,
        "get_nearest_shelters",
        lambda *a, **kw: [],
    )
    monkeypatch.setattr(
        prediction_routes.terrain_service,
        "get_terrain_profile",
        lambda *a, **kw: {
            "elevation_m": 44.0,
            "slope_deg": 1.0,
            "slope_available": True,
            "terrain_source": "TestMock",
        },
    )
    monkeypatch.setattr(
        prediction_routes,
        "get_spei_summary_for_location",
        lambda *a, **kw: None,
    )
    prediction_routes.PREDICTION_CACHE.clear()
    client = TestClient(app)

    r_get = client.get("/api/alerts/official", params={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"})
    assert r_get.status_code == 200
    assert r_get.json()["status"] == "ok"
    assert len(r_get.json()["matched_alerts"]) == 1

    r_pred = client.post("/api/predict", json={"lat": 20.2961, "lon": 85.8245, "name": "Bhubaneswar"})
    assert r_pred.status_code == 200
    assert r_pred.json()["official_alerts"] == fake_summary
