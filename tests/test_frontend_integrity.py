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
    """UI-honesty A: prediction.js labels rule-based hazards honestly as Experimental Rule Engine."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    assert "Experimental Rule Engine" in pred_js
    assert "ML Retired" not in pred_js
    assert "ML Retired" not in (FRONTEND_DIR / "prediction.html").read_text(encoding="utf-8")
    assert "ML Retired" not in (FRONTEND_DIR / "analytics.html").read_text(encoding="utf-8")
    assert "ML Retired" not in (FRONTEND_DIR / "js" / "analytics.js").read_text(encoding="utf-8")
    assert "ML Retired" not in (FRONTEND_DIR / "about.html").read_text(encoding="utf-8")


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


def test_alerts_page_escapes_zone_name():
    """XSS guard: alerts-page.js must escape targetZoneName before innerHTML."""
    import re

    alerts_js = (FRONTEND_DIR / "js" / "alerts-page.js").read_text(encoding="utf-8")
    assert "escapeHtml(targetZoneName)" in alerts_js, (
        "alerts-page.js must wrap targetZoneName in escapeHtml()"
    )
    raw_html_hits = re.findall(r"innerHTML\s*\+?=\s*`[^`]*\$\{targetZoneName\}[^`]*`", alerts_js)
    assert raw_html_hits == [], (
        f"alerts-page.js still interpolates raw targetZoneName into innerHTML: {raw_html_hits}"
    )


def test_shared_escape_html_exists():
    """Phase 1B: shared escapeHtml helper exists in frontend/js/utils.js."""
    utils = (FRONTEND_DIR / "js" / "utils.js").read_text(encoding="utf-8")
    assert "function escapeHtml" in utils
    assert "&amp;" in utils and "&lt;" in utils and "&quot;" in utils and "&#39;" in utils


def test_no_unescaped_innerhtml_with_dynamic_data():
    """Heuristic tripwire: innerHTML template literals interpolating ${...}
    must wrap values in escapeHtml() (only pre-escaped rowsHtml composite in
    prediction.js is allowlisted)."""
    import re

    suspicious = []
    for js_file in sorted((FRONTEND_DIR / "js").glob("*.js")):
        content = js_file.read_text(encoding="utf-8")
        for m in re.finditer(r"innerHTML\s*=\s*`[^`]*\$\{[^}]*\}[^`]*`", content):
            snippet = m.group(0)
            if "escapeHtml(" in snippet:
                continue
            # Allowlist: prediction.js primary-feed panel renders pre-escaped rowsHtml
            if js_file.name == "prediction.js" and "${rowsHtml}" in snippet:
                continue
            line_no = content[: m.start()].count("\n") + 1
            suspicious.append(f"{js_file.name}:{line_no}")
    assert suspicious == [], (
        f"innerHTML template literals with raw interpolation remain: {suspicious}"
    )


def test_no_inline_onclick_with_dynamic_data():
    """Phase 1C: no inline event handler interpolating ${...} or string concat
    across frontend/js/*.js and frontend/*.html (uses data-* delegation)."""
    import re

    pat = re.compile(
        r"""(onclick|onerror|onload|onmouseover|onchange)\s*=\s*("[^"]*"|'[^']*'|`[^`]*`)"""
    )
    suspicious = []
    files = sorted(
        list((FRONTEND_DIR / "js").glob("*.js")) + list(FRONTEND_DIR.glob("*.html"))
    )
    for f in files:
        if f.name.endswith(".min.js"):
            continue
        content = f.read_text(encoding="utf-8")
        for m in pat.finditer(content):
            val = m.group(2)
            if "${" in val or "'+'" in val or '"+"' in val or "' +" in val or "+ '" in val:
                line = content[: m.start()].count("\n") + 1
                suspicious.append(f"{f.name}:{line}")
    assert suspicious == [], f"Inline handlers with dynamic data remain: {suspicious}"


def test_mobile_app_escapes_dynamic_innerhtml():
    """Phase 1C: mobile_app.html loads utils.js and escapes dynamic innerHTML."""
    mobile = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    assert 'src="js/utils.js"' in mobile
    assert "escapeHtml(" in mobile


def test_3d_view_escapes_dynamic_innerhtml():
    """Phase 1C: 3d-view.html loads utils.js in <head> and escapes dynamic title."""
    v3d = (FRONTEND_DIR / "3d-view.html").read_text(encoding="utf-8")
    assert v3d.index('src="js/utils.js"') < v3d.index("</head>")
    assert "escapeHtml(currentName)" in v3d


def test_3d_view_details_html_escapes_dynamic_values():
    """VERIFY-1C-FIX: 3d-view.html detailsHtml escapes all dynamic API values."""
    c = (FRONTEND_DIR / "3d-view.html").read_text(encoding="utf-8")
    start = c.index("const detailsHtml = `")
    end = c.index("</div>`;", start)
    details_block = c[start:end]
    for raw in [
        "${loc.name}",
        "${risk}",
        "${threat.toUpperCase()}",
        "${weather?.temperature",
        "${weather?.wind_speed",
        "${weather?.rainfall",
    ]:
        assert raw not in details_block, f"raw interpolation still present in detailsHtml: {raw}"


def test_mobile_app_citizen_reports_escaped():
    """VERIFY-1C-FIX: mobile_app.html escapes stored citizen report fields."""
    c = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    for raw in ["${r.description}", "${r.severity}", "${r.reporter_id", "${r.report_type"]:
        assert raw not in c, f"citizen report XSS vector remains: {raw}"


def test_mobile_app_alerts_and_predictions_escaped():
    """VERIFY-1C-FIX: mobile_app.html escapes alerts, predictions, directions, and openMapSheet fields."""
    c = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    for raw in [
        "${a.title",
        "${a.severity}",
        "${a.description",
        "${p.name}",
        "${p.overall_risk}",
        "${p.primary_threat",
        "${st.instruction",
        "${st.distance",
        "${rd.reason}",
        "${v.mission}",
    ]:
        assert raw not in c, f"raw interpolation still present in mobile_app.html: {raw}"


def test_prediction_js_wires_lhasa_primary_predictor():
    """Option B: prediction.js renders primary_predictor['landslide'] / LHASA safely."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    assert "'landslide'" in pred_js
    assert "NASA LHASA v2" in pred_js
    assert "LHASA unavailable (sync via fetch_lhasa.py)" in pred_js
    assert "external_ml" in pred_js and "lhasa_applied" in pred_js
    assert "external ML override" in pred_js
    assert "escapeHtml(_formatFeedHeadline(" in pred_js
    assert "escapeHtml(_formatSupportingRuleLine(" in pred_js
    assert "escapeHtml(entry.source" in pred_js


def test_prediction_js_wires_sachet_official_alerts():
    """Option B: prediction UI renders NDMA SACHET official_alerts with escapeHtml."""
    pred_html = (FRONTEND_DIR / "prediction.html").read_text(encoding="utf-8")
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    assert 'id="officialAlertsPanel"' in pred_html
    assert "renderOfficialAlerts(data.official_alerts)" in pred_js
    assert "NDMA SACHET (CAP v1.2)" in pred_js
    for expr in (
        "escapeHtml(a.headline || a.event",
        "escapeHtml(a.event",
        "escapeHtml(a.severity",
        "escapeHtml(a.area_desc",
        "escapeHtml(a.expires",
    ):
        assert expr in pred_js, f"missing escapeHtml guard for {expr}"


def test_demo_mode_501_handled_gracefully():
    """Option B: satellite.js and /api/vehicles/live callers handle HTTP 501 visibly."""
    sat_js = (FRONTEND_DIR / "js" / "satellite.js").read_text(encoding="utf-8")
    map_js = (FRONTEND_DIR / "js" / "map.js").read_text(encoding="utf-8")
    mobile_html = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")

    for name, src in (
        ("satellite.js", sat_js),
        ("map.js", map_js),
        ("mobile_app.html", mobile_html),
    ):
        assert "status === 501" in src, f"{name} must check response status === 501"
        assert "Demo disabled (set DEMO_MODE=true)" in src, (
            f"{name} must show visible demo-disabled message on 501"
        )
    assert "handleSatelliteResponse(" in sat_js
    assert "escapeHtml(DEMO_DISABLED_MSG)" in sat_js
    assert "escapeHtml(detailText" in sat_js


def test_no_legacy_syne_or_outfit_fonts():
    """Phase 4: enforce Space Grotesk / Inter / JetBrains Mono — ban legacy Syne/Outfit."""
    files = (
        list(FRONTEND_DIR.glob("*.html"))
        + list((FRONTEND_DIR / "css").glob("*.css"))
        + list((FRONTEND_DIR / "js").glob("*.js"))
    )
    hits = []
    for f in files:
        if f.name.endswith(".min.js"):
            continue
        text = f.read_text(encoding="utf-8")
        if re.search(r"\b(Syne|Outfit)\b", text):
            hits.append(f.name)
    assert hits == [], f"Legacy Syne/Outfit font references remain in: {hits}"


def test_focus_visible_and_key_aria_labels():
    """Phase 4: global :focus-visible outline and aria-label attributes on key controls."""
    main_css = (FRONTEND_DIR / "css" / "main.css").read_text(encoding="utf-8")
    index_html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    pred_html = (FRONTEND_DIR / "prediction.html").read_text(encoding="utf-8")

    assert ":focus-visible" in main_css
    assert "aria-label=" in index_html
    assert 'id="scanRegionsBtn"' in index_html
    assert 'aria-label="Search location' in pred_html
    assert 'aria-label="Use current GPS location"' in pred_html


def test_dashboard_no_auto_18_city_predict_storm():
    """Phase 4: dashboard loadMonitoredRegions reads cached history instead of auto-POST /predict."""
    js = (FRONTEND_DIR / "js" / "dashboard.js").read_text(encoding="utf-8")
    start = js.index("async function loadMonitoredRegions()")
    end = js.index("async function scanMonitoredRegions()")
    load_block = js[start:end]
    assert "/predictions/history" in js
    assert "fetchSharedPredictionHistory" in load_block or "/predictions/history" in load_block
    assert "fetch(`${API_BASE_URL}/predict`" not in load_block

    scan_block = js[end : js.index("function animateValue")]
    assert "predResp.status === 429" in scan_block
    assert ".slice(0, 6)" in scan_block


def test_mobile_app_honesty_feeds_and_bridge():
    """ORION mobile web app uses live Render fallback, removes fake fallbacks, and wires live feeds."""
    mobile = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    mobile_css = (FRONTEND_DIR / "css" / "mobile.css").read_text(encoding="utf-8")

    assert "https://orion-6iiz.onrender.com/api" in mobile
    assert "192.168." not in mobile
    assert "REQUEST_NATIVE_LOCATION" in mobile
    assert "SDARS" not in mobile_css

    for fake in (
        "'12%'",
        "'0.42'",
        "'-0.15'",
        "'0.31'",
        "Kalinga Stadium",
        "Landsat-9",
        "INSAT-3DR",
        "|| 18",
        "fallbackDist * 3.5",
    ):
        assert fake not in mobile, f"Stale/fake fallback remains in mobile_app.html: {fake}"

    assert "data.primary_predictor" in mobile and "'landslide'" in mobile
    assert "LHASA unavailable (sync via fetch_lhasa.py)" in mobile
    assert "buildOfficialAlertsHtml(data.official_alerts)" in mobile
    assert "/alerts/official" in mobile
    assert "/drought/spei" in mobile
    assert "getDemoModeEnabled()" in mobile
    assert "if (!res.ok)" in mobile[mobile.index("async function triggerSosBroadcast()") :]


def test_orion_mobile_expo_wrapper_config():
    """ORION Expo wrapper targets live Render URL, persists storage, and handles both GPS bridge types."""
    mobile_root = FRONTEND_DIR.parent / "orion-mobile"
    app_js = (mobile_root / "App.js").read_text(encoding="utf-8")
    app_json = (mobile_root / "app.json").read_text(encoding="utf-8")
    pkg_json = (mobile_root / "package.json").read_text(encoding="utf-8")

    assert "https://orion-6iiz.onrender.com/mobile_app.html" in app_js
    assert "incognito={true}" not in app_js
    assert "REQUEST_NATIVE_LOCATION" in app_js
    assert "REQUEST_LOCATION" in app_js
    assert "tel:" in app_js
    assert '"name": "ORION Alert"' in app_json
    assert '"slug": "orion-mobile"' in app_json
    assert '"package": "com.orion.disasteralert"' in app_json
    assert '"name": "orion-mobile"' in pkg_json


def test_mobile_p0_routing_token_scope_gps_and_offline_sos():
    """Mobile P0 fixes: routes/find POST, no offset fallback, scoped Cesium token, no hardcoded city, offline SOS."""
    mobile = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    server_py = (FRONTEND_DIR.parent / "backend" / "api" / "server.py").read_text(encoding="utf-8")
    app_js = (FRONTEND_DIR.parent / "orion-mobile" / "App.js").read_text(encoding="utf-8")

    # P0-1 & P0-2: Evac routing uses POST /api/routes/find with no fake coordinate offset fallback
    assert "route/optimize" not in mobile
    assert "/routes/find" in mobile
    routes_block = mobile[mobile.index("/routes/find") : mobile.index("/routes/find") + 160]
    assert "POST" in routes_block
    assert "userLat + 0.04" not in mobile
    assert "userLon + 0.03" not in mobile
    assert "Select a destination from the list" in mobile

    # P0-3: CESIUM_ION_TOKEN is only injected for Cesium page(s), excluding mobile_app.html
    assert '_CESIUM_PAGES = frozenset({"3d-view.html"})' in server_py
    assert "if filename in _CESIUM_PAGES:" in server_py
    assert '"mobile_app.html"' not in server_py.split("_CESIUM_PAGES")[1].split("\n", 1)[0]

    # P0-4: Offline SOS tel:112 / tel:1070 buttons present in native loading/error views
    assert "tel:112" in app_js
    assert "tel:1070" in app_js
    assert "Call 112 (Emergency)" in app_js
    assert "Call 1070 (Helpline)" in app_js
    assert "server may be starting (up to 15s)" in app_js

    # P0-5: Hardcoded default city removed from AI Scan lead card
    assert "Bhawanipatna" not in mobile
    assert "Acquiring sector..." in mobile
    assert "Waiting for GPS fix..." in mobile


def test_mobile_p1_auth_resilience_headlines_native_map_a11y():
    """Mobile P1 fixes: OTP login UI, fetchJson/429/cache, primary_predictor parity, App.js UX, map/a11y."""
    mobile = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    mobile_css = (FRONTEND_DIR / "css" / "mobile.css").read_text(encoding="utf-8")
    app_js = (FRONTEND_DIR.parent / "orion-mobile" / "App.js").read_text(encoding="utf-8")

    # Step 2: OTP login modal + Bearer token + 401/403 handling
    assert 'id="loginModal"' in mobile
    assert "/auth/login" in mobile
    assert "/auth/verify" in mobile
    assert "AUTH_TOKEN_KEY = 'orion_token'" in mobile
    assert "Authorization" in mobile and "Bearer ${token}" in mobile
    assert "Admin/Operator role required" in mobile
    assert "logoutMobileAuth" in mobile

    # Step 3: Shared fetchJson helper + AbortController + 429 + offline cache
    assert "async function fetchJson(" in mobile
    assert "new AbortController()" in mobile
    assert "Too many requests — wait a moment" in mobile
    assert "orion_cache_alerts" in mobile
    assert "orion_cache_resources" in mobile
    assert "Cached / stale" in mobile

    # Step 4: All 5 primary_predictor feeds + pred.experimental driven badge
    pp_fn = mobile[mobile.index("function buildPrimaryPredictorPanelHtml") : mobile.index("async function resolveScanCoordinates")]
    for h in ("'cyclone'", "'flood'", "'fire'", "'storm_surge'", "'landslide'"):
        assert h in pp_fn, f"Missing primary_predictor feed {h} in mobile_app.html"
    assert "(Experimental)" not in mobile
    assert "pred.experimental === true" in mobile

    # Step 5: App.js BackHandler + SafeAreaView + scoped onHttpError + __DEV__ GPS log
    assert "BackHandler" in app_js
    assert "SafeAreaView" in app_js
    assert "nativeEvent?.url" in app_js
    assert "if (__DEV__)" in app_js

    # Step 6: Map bottom-sheet-only on marker clicks + pinch-zoom + aria-labels + :focus-visible
    assert "circle.bindPopup(" not in mobile
    assert "marker.bindPopup(" not in mobile
    assert "user-scalable=no" not in mobile
    assert "maximum-scale=1.0" not in mobile
    assert mobile.count("aria-label=") >= 10
    assert ":focus-visible" in mobile_css


def test_technology_chain_labels_and_no_overclaims():
    """Technology-chain headlines lead with machines/models + provenance 'via ' badges; no overclaims."""
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    pred_html = (FRONTEND_DIR / "prediction.html").read_text(encoding="utf-8")
    mobile_html = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")

    assert "upstream_chain" in pred_js
    assert "via ${src}" in pred_js
    assert "renderTechnologyChainPanel(data.hazard_technology)" in pred_js
    assert "Machines &amp; Technology" in pred_html or "Machines & Technology" in pred_html
    assert 'id="technologyChainPanel"' in pred_html
    assert "upstream_chain" in mobile_html
    assert "via ${src}" in mobile_html
    assert "View technology chain (8 hazards)" in mobile_html

    overclaim_patterns = [
        re.compile(r"we operate satellite", re.I),
        re.compile(r"our satellite", re.I),
        re.compile(r"Hurricane Hunters", re.I),
    ]
    for name, text in (
        ("prediction.js", pred_js),
        ("prediction.html", pred_html),
        ("mobile_app.html", mobile_html),
    ):
        for pat in overclaim_patterns:
            assert not pat.search(text), f"Overclaim phrase {pat.pattern!r} found in {name}"


def test_dashboard_heartbeat_technology_popups():
    """Dashboard heartbeat tiles expose accessible hover/focus/tap technology-stack popups."""
    index_html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    dash_js = (FRONTEND_DIR / "js" / "dashboard.js").read_text(encoding="utf-8")
    dash_css = (FRONTEND_DIR / "css" / "dashboard.css").read_text(encoding="utf-8")

    assert "/hazards/technology" in dash_js
    assert "hazardTechPopover" in dash_js
    assert "upstream_chain" in dash_js
    assert "via ${escapeHtml(prov)}" in dash_js
    assert "escapeHtml(" in dash_js

    for key in (
        "fire", "flood", "cyclone", "heatwave",
        "landslide", "drought", "storm_surge", "lightning",
        "monitored_cities",
    ):
        assert f'data-tech-key="{key}"' in index_html, f"Missing data-tech-key={key} in index.html"
    assert index_html.count('aria-describedby="hazardTechPopover"') == 9
    assert index_html.count('tabindex="0"') >= 9
    assert "#hazardTechPopover" in dash_css or ".hazard-tech-popover" in dash_css
    assert ":focus-visible" in dash_css

    overclaim_patterns = [
        re.compile(r"we operate satellite", re.I),
        re.compile(r"our satellite", re.I),
        re.compile(r"Hurricane Hunters", re.I),
    ]
    for name, text in (
        ("index.html", index_html),
        ("dashboard.js", dash_js),
        ("dashboard.css", dash_css),
    ):
        for pat in overclaim_patterns:
            assert not pat.search(text), f"Overclaim phrase {pat.pattern!r} found in {name}"


def test_prediction_js_wires_watchman_panel():
    """Prediction page wires experimental Watchman anomaly chips + escaped drivers + data_health."""
    pred_html = (FRONTEND_DIR / "prediction.html").read_text(encoding="utf-8")
    pred_js = (FRONTEND_DIR / "js" / "prediction.js").read_text(encoding="utf-8")
    pred_css = (FRONTEND_DIR / "css" / "prediction.css").read_text(encoding="utf-8")

    assert 'id="watchmanPanel"' in pred_html
    assert "WATCHMAN" in pred_html
    assert "EXPERIMENTAL" in pred_html

    assert "renderWatchmanPanel" in pred_js
    assert "/watchman?" in pred_js
    assert "watchmanChips" in pred_js
    assert "watchmanNote" in pred_js
    assert "escapeHtml(" in pred_js

    start = pred_js.index("async function renderWatchmanPanel(")
    end = pred_js.index("function renderTechnologyChainPanel(")
    wm_block = pred_js[start:end]
    assert "escapeHtml(text)" in wm_block
    assert "noteEl.textContent" in wm_block
    assert "probability" not in wm_block.lower()

    for cls in (".wm-chip", ".wm-pill", ".wm-normal", ".wm-elevated", ".wm-extreme", ".wm-unavailable", ".wm-driver", ".wm-health"):
        assert cls in pred_css, f"Missing Watchman CSS class {cls}"


def test_mobile_watchman_block():
    """Mobile AI Scan tab wires collapsible experimental Watchman chips + data_health using fetchJson."""
    mobile_html = (FRONTEND_DIR / "mobile_app.html").read_text(encoding="utf-8")
    mobile_css = (FRONTEND_DIR / "css" / "mobile.css").read_text(encoding="utf-8")

    assert 'id="watchmanDetails"' in mobile_html
    assert 'id="watchmanChips"' in mobile_html
    assert "WATCHMAN" in mobile_html
    assert "EXPERIMENTAL" in mobile_html
    assert "renderWatchman" in mobile_html
    assert "/watchman?" in mobile_html
    assert "fetchJson(" in mobile_html

    start = mobile_html.index("async function renderWatchman(")
    end = mobile_html.index("// ══", start)
    wm_block = mobile_html[start:end]
    assert "fetchJson(" in wm_block
    assert "escapeHtml(text)" in wm_block
    assert "escapeHtml(msg)" in wm_block
    assert "noteEl.textContent" in wm_block
    assert "probability" not in wm_block.lower()

    for cls in (".wm-details", ".wm-chip", ".wm-pill", ".wm-normal", ".wm-elevated", ".wm-extreme", ".wm-unavailable", ".wm-health"):
        assert cls in mobile_css, f"Missing mobile Watchman CSS class {cls}"
