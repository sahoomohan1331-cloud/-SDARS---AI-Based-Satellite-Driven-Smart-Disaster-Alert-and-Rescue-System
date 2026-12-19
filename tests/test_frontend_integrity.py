import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT / "frontend"


def test_frontend_no_fabricated_metrics():
    """Ensure prediction/analytics/about views do not contain hardcoded accuracy benchmarks."""
    banned_patterns = [
        re.compile(r"Acc:\s*9\d\.\d%"),
        re.compile(r"\b(95\.8|96\.2|97\.2|94\.5|96\.1)%"),
        re.compile(r"RF-Ensemble Active"),
        re.compile(r"RUNNING RANDOM FOREST ENSEMBLE"),
        re.compile(r"Sentinel Hub"),
        re.compile(r"48 combined features"),
    ]
    targets = [
        FRONTEND_DIR / "prediction.html",
        FRONTEND_DIR / "analytics.html",
        FRONTEND_DIR / "about.html",
        FRONTEND_DIR / "js" / "prediction.js",
        FRONTEND_DIR / "js" / "analytics.js",
    ]
    for path in targets:
        content = path.read_text(encoding="utf-8")
        for pat in banned_patterns:
            assert not pat.search(content), f"Found banned pattern {pat.pattern!r} in {path.name}"

    prediction_banned = [
        re.compile(r"XGBoost \+ Physics Active"),
        re.compile(r"Evaluating Calibrated XGBoost"),
        re.compile(r"Neural Link Error"),
        re.compile(r"CAPE / Humidity Proxy"),
        re.compile(r"Calibrated XGBoost • Loading"),
    ]
    for path in (FRONTEND_DIR / "prediction.html", FRONTEND_DIR / "js" / "prediction.js"):
        content = path.read_text(encoding="utf-8")
        for pat in prediction_banned:
            assert not pat.search(content), f"Found banned pattern {pat.pattern!r} in {path.name}"

    heartbeat_analytics_banned = [
        re.compile(r"XGBOOST \+ PHYSICS ENGINE"),
        re.compile(r"CAPE &(?:amp;)? Convective"),
        re.compile(r"Real ERA5 Land Grid"),
        re.compile(r"Mean Holdout PR-AUC"),
        re.compile(r"Monitored Nodes"),
        re.compile(r"CAPE / Humidity Proxy"),
    ]
    for path in (
        FRONTEND_DIR / "index.html",
        FRONTEND_DIR / "analytics.html",
        FRONTEND_DIR / "js" / "analytics.js",
    ):
        content = path.read_text(encoding="utf-8")
        for pat in heartbeat_analytics_banned:
            assert not pat.search(content), f"Found banned pattern {pat.pattern!r} in {path.name}"

    about_alerts_mobile_banned = [
        re.compile(r"4 ML \+ 4 Rules"),
        re.compile(r"Global AI Predictions"),
        re.compile(r"Raw AI Output"),
        re.compile(r"CLOUD-SIGHT AI"),
        re.compile(r"FETCHING MULTI-MODAL SENTINEL-2"),
        re.compile(r"CAPE Convective"),
        re.compile(r"Sentinel-2 spectral indices"),
        re.compile(r"Nasa/Sentinel Data Fusion"),
        re.compile(r"SENTINEL-2 HUB"),
        re.compile(r"ERA5 2024 ACTIVE"),
        re.compile(r"Real 2024 ERA5 Telemetry"),
    ]
    for path in (
        FRONTEND_DIR / "about.html",
        FRONTEND_DIR / "alerts.html",
        FRONTEND_DIR / "js" / "alerts-page.js",
        FRONTEND_DIR / "mobile_app.html",
        FRONTEND_DIR / "3d-view.html",
        FRONTEND_DIR / "js" / "nav.js",
        FRONTEND_DIR / "satellite.html",
    ):
        content = path.read_text(encoding="utf-8")
        for pat in about_alerts_mobile_banned:
            assert not pat.search(content), f"Found banned pattern {pat.pattern!r} in {path.name}"


def test_frontend_orion_branding():
    """Ensure visible HTML titles and headings use ORION rather than legacy SDARS branding."""
    html_files = list(FRONTEND_DIR.glob("*.html"))
    assert html_files, "Expected frontend HTML files"
    for html in html_files:
        text = html.read_text(encoding="utf-8")
        title_match = re.search(r"<title>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
        if title_match:
            assert "SDARS" not in title_match.group(1), f"Legacy SDARS branding in <title> of {html.name}"


def test_frontend_wires_real_metrics_and_terrain():
    """Ensure UI scripts consume /api/models/metrics and expose live slope & hydro data sources."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    analytics_js = (FRONTEND_DIR / "js" / "analytics.js").read_text(encoding="utf-8")
    map_js = (FRONTEND_DIR / "js" / "map.js").read_text(encoding="utf-8")

    assert "/models/metrics" in pred_js
    assert "slope_available" in pred_js
    assert "/models/metrics" in analytics_js
    assert "/analytics/summary" in analytics_js
    assert "data_source" in map_js
    assert "slope_available" in map_js



def test_prediction_js_renders_primary_predictor():
    """Plan A-2: prediction.js renders the primary_predictor field."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    assert "primary_predictor" in pred_js, (
        "prediction.js must reference primary_predictor"
    )
    assert "GDACS" in pred_js or "GloFAS" in pred_js or "FIRMS" in pred_js, (
        "prediction.js must reference at least one feed source name"
    )


def test_readme_documents_prediction_architecture():
    """Plan A-2: README documents prediction via integration."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "primary_predictor" in readme or "validated feed predictions" in readme.lower()
    assert "GDACS" in readme and "GloFAS" in readme and "FIRMS" in readme


def test_prediction_js_renders_retired_ml_label():
    """UI-honesty A: prediction.js renders Rule-Based (ML Retired) for retired ML hazards."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    assert "Rule-Based (ML Retired)" in pred_js


def test_dashboard_no_random_fallback():
    """UI-honesty B: dashboard.js must not fabricate random KPI values when offline."""
    js = (FRONTEND_DIR / "js" / "dashboard.js").read_text(encoding="utf-8")
    assert "Math.random" not in js, "dashboard.js must not fabricate random KPI values"


def test_satellite_page_has_demo_disclaimer():
    """UI-honesty C: satellite.html visibly marks its output as synthetic demo data."""
    sat = (FRONTEND_DIR / "satellite.html").read_text(encoding="utf-8")
    assert "SYNTHETIC DEMO OUTPUT" in sat or "not connected" in sat.lower()


def test_about_page_ml_retired():
    """UI-honesty C: about.html documents retired ML / experimental rules honestly."""
    about = (FRONTEND_DIR / "about.html").read_text(encoding="utf-8")
    assert "retired" in about.lower() or "experimental rule" in about.lower()
