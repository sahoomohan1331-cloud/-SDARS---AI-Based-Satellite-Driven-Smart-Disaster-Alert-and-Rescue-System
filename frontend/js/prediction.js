/**
 * ORION Prediction Tool - External Feed & Rule Evaluation Client
 * Handles feed-backed hazard headlines, rule-based checks, and metric provenance
 */

// Initialize Chart.js defaults
Chart.defaults.color = '#a8b3cf';
Chart.defaults.font.family = 'Inter, sans-serif';

// Standardized API Base URL - Dynamic detection to handle localhost vs 127.0.0.1
const API_BASE_URL = window.API_BASE_URL || `http://${window.location.hostname}:8000/api`;
console.log(" API Connection Point:", API_BASE_URL);

// Global Error Tracker for user feedback
window.onerror = function (message, source, lineno, colno, error) {
    console.error("ORION JS Error:", message, "at", source, ":", lineno);
    if (window.showError) {
        showError(`Analysis Error: ${message.split(':').pop()}`);
    }
    return false;
};

function toggleManualInput(e) {
    if (e) e.preventDefault();
    const zone = document.getElementById('manualInput');
    if (zone) zone.classList.toggle('hidden');
}

// New: History loading with safe data attributes (XSS Fix)
async function loadHistorySidebar() {
    const list = document.getElementById('historicalPredictionsList');
    if (!list) return;

    try {
        const response = await fetch(`${API_BASE_URL}/predictions/history`);
        const history = await response.json();

        if (!history || history.length === 0) {
            list.innerHTML = `<div class="history-item">No archives found.</div>`;
            return;
        }

        list.innerHTML = '';
        history.forEach(item => {
            const div = document.createElement('div');
            div.className = 'history-item';
            div.dataset.name = item.name;
            div.dataset.lat = item.lat;
            div.dataset.lon = item.lon;

            // Map risk to Japan 5-Level badge
            const riskLevel = item.overall_risk ? item.overall_risk.toUpperCase() : 'L1';
            let japanLabel = 'L1 NORMAL';
            let badgeClass = 'l1';
            if (riskLevel === 'HIGH' || riskLevel === 'L4') {
                japanLabel = ' L4 EVACUATE';
                badgeClass = 'l4';
            } else if (riskLevel === 'EXTREME' || riskLevel === 'L5') {
                japanLabel = ' L5 EXTREME';
                badgeClass = 'l5';
            } else if (riskLevel === 'MEDIUM' || riskLevel === 'L3') {
                japanLabel = ' L3 PREPARE';
                badgeClass = 'l3';
            } else if (riskLevel === 'L2' || riskLevel === 'ADVISORY') {
                japanLabel = ' L2 WATCH';
                badgeClass = 'l2';
            }

            const hName = document.createElement('div');
            hName.className = 'h-name';
            hName.textContent = item.name;

            const hMeta = document.createElement('div');
            hMeta.className = 'h-meta';
            hMeta.innerHTML = `<span class="risk-badge ${escapeHtml(badgeClass)}" style="font-size: 10px; padding: 2px 6px;">${escapeHtml(japanLabel)}</span> ${escapeHtml((item.primary_threat || 'General').toUpperCase())}`;

            const hTime = document.createElement('div');
            hTime.className = 'h-time';
            hTime.textContent = new Date(item.timestamp).toLocaleTimeString();

            div.appendChild(hName);
            div.appendChild(hMeta);
            div.appendChild(hTime);

            div.addEventListener('click', () => {
                fetchAndDisplayHistorical(item.name, item.lat, item.lon);
            });

            list.appendChild(div);
        });
    } catch (err) {
        list.innerHTML = `<div class="history-item error">Sync Error</div>`;
    }
}

async function fetchAndDisplayHistorical(name, lat, lon) {
    fillPredictionInputs(lat, lon, name);
}

function writeToNeuralLog(lines) {
    const log = document.getElementById('neuralLogOutput');
    log.innerHTML = '';
    log.className = 'neural-reasoning cyber-scanner'; // Apply the new styles
    let i = 0;

    function addLine() {
        if (i < lines.length) {
            const line = document.createElement('div');
            line.className = 'log-line';
            // First line gets the typing-text effect for extra impact
            if (i === 0) {
                line.innerHTML = `<span class="prompt">></span> <span class="typing-text">${escapeHtml(lines[i])}</span>`;
            } else {
                line.innerHTML = `<span class="prompt">></span> ${escapeHtml(lines[i])}`;
            }
            log.appendChild(line);
            log.scrollTop = log.scrollHeight;
            i++;
            setTimeout(addLine, i === 0 ? 1000 : 150); // Delay first line for dramatic effect
        }
    }
    addLine();
}

let _activePredictionKey = null;

async function runPrediction() {
    const lat = document.getElementById('latitude').value;
    const lon = document.getElementById('longitude').value;
    let name = document.getElementById('locationName').value;

    // Get name from search input if not set
    if (!name || name === 'Target Zone') {
        name = document.getElementById('predictionSearchInput')?.value || 'Target Zone';
    }

    if (lat === '' || lon === '' || lat === null || lon === null) {
        showNoPredictionMessage();
        return;
    }

    const requestKey = `${parseFloat(lat).toFixed(4)}_${parseFloat(lon).toFixed(4)}_${name}`;
    if (_activePredictionKey === requestKey) {
        console.info('Ignoring duplicate in-flight prediction request for', requestKey);
        return;
    }
    _activePredictionKey = requestKey;

    showLoading();

    try {
        const response = await fetch(`${API_BASE_URL}/predict`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ lat: parseFloat(lat), lon: parseFloat(lon), name: name })
        });

        if (!response.ok) throw new Error("Satellite Link Timeout");

        const data = await response.json();
        console.log(" Intelligence Data Received:", data);

        if (!data || !data.primary_threat) {
            throw new Error("Invalid AI Response Structure");
        }

        const logLines = [
            `QUERYING LIVE FEEDS & WEATHER API...`,
            `TARGET: ${name} [${lat}, ${lon}]`,
            `CONNECTING TO NASA VIIRS SATELLITE...`,
            `SATELLITE DATA RECEIVED: ${(data.fire && data.fire.reasons) ? (data.fire.reasons[0] || 'No thermal alerts') : 'Data link stable'}`,
            `FETCHING OPEN-METEO ATMOSPHERIC DATA...`,
            `WEATHER VECTOR: Temp=${data.current_weather?.temperature || '??'}C, Humid=${data.current_weather?.humidity || '??'}%`,
            `EVALUATING EXPERIMENTAL PHYSICS RULES...`,
            `INFERENCE COMPLETE: Primary Threat = ${data.primary_threat.toUpperCase()}`,
            `CONFIDENCE SCORE: ${Math.round((data[data.primary_threat]?.confidence || 0) * 100)}%`
        ];
        writeToNeuralLog(logLines);

        renderDetailedResults(data, name);
        loadHistorySidebar(); // Refresh list
    } catch (err) {
        console.error("Analysis Failed:", err);
        alert("CRITICAL: Strategic data fetch failed. Check server status.");
        hideLoading();
    } finally {
        if (_activePredictionKey === requestKey) {
            _activePredictionKey = null;
        }
    }
}

// Consolidated function to fill all inputs and trigger analysis
async function fillPredictionInputs(lat, lon, name) {
    console.log("️ Filling Intelligence Inputs:", { lat, lon, name });

    const latInput = document.getElementById('latitude');
    const lonInput = document.getElementById('longitude');
    const nameInput = document.getElementById('locationName');
    const searchInput = document.getElementById('predictionSearchInput');

    if (latInput) latInput.value = lat;
    if (lonInput) lonInput.value = lon;

    // Use name or fallback
    let displayName = name || 'Target Zone';

    // If name is generic or missing, try to resolve it from coordinates
    const isGeneric = !name || name === 'Target Zone' || name === 'Coordinate Scan' || name === 'Current Location';

    if (isGeneric && lat && lon) {
        try {
            console.log("️ Resolving location name for coordinates:", { lat, lon });
            const geoRes = await fetch(
                `https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lon}&format=json`,
                { headers: { 'User-Agent': 'ORION-System/1.0' } }
            );
            const geoData = await geoRes.json();
            const addr = geoData.address || {};
            displayName = addr.city || addr.town || addr.village || addr.suburb || addr.state || addr.country || `${lat}, ${lon}`;
            console.log("[ORION] Location resolved:", displayName);
        } catch (e) {
            console.warn("Location resolution failed, using fallback:", e);
        }
    }

    if (nameInput) nameInput.value = displayName;
    if (searchInput) searchInput.value = displayName;

    // Show manual input zone to confirm coordinates
    const manualZone = document.getElementById('manualInput');
    if (manualZone && (lat || lon)) {
        manualZone.classList.remove('hidden');
    }

    // Trigger analysis
    runPrediction();
}

function selectLocation(lat, lon, name) {
    fillPredictionInputs(lat, lon, name);
}

function showLoading() {
    document.getElementById('loading').classList.remove('hidden');
    document.getElementById('results').classList.add('hidden');

    // Animate loading steps
    const steps = document.querySelectorAll('.loading-steps .step');
    let currentStep = 0;
    const interval = setInterval(() => {
        steps.forEach(s => s.classList.remove('active'));
        steps[currentStep].classList.add('active');
        currentStep++;
        if (currentStep >= steps.length) clearInterval(interval);
    }, 800);
}

function hideLoading() {
    document.getElementById('loading').classList.add('hidden');
}

function renderDetailedResults(data, name) {
    hideLoading();
    document.getElementById('results').classList.remove('hidden');

    // 1. Header & Timestamp
    document.getElementById('resultLocation').innerText = `Strategic Report: ${name}`;
    document.getElementById('resultTimestamp').innerText = `Analysis finalized at ${new Date().toLocaleTimeString()}`;

    // 2. Primary Threat Banner
    renderThreatBanner(data);

    // 2a. Official NDMA SACHET CAP Alerts
    renderOfficialAlerts(data.official_alerts);

    // 2b. Validated External Feed Headline (Plan A-2 + LHASA)
    renderPrimaryPrediction(data);

    // 2c. Machines & Technology Chain (all 8 hazards)
    renderTechnologyChainPanel(data.hazard_technology);

    // 2d. Watchman experimental anomaly & feed-health monitor (fire-and-forget async)
    const wmLoc = (data && data.location) || {};
    const wmLat = data.latitude ?? wmLoc.lat ?? document.getElementById('latitude')?.value;
    const wmLon = data.longitude ?? wmLoc.lon ?? document.getElementById('longitude')?.value;
    renderWatchmanPanel(wmLat, wmLon);

    // 3. Risk Cards - ALL 8 HAZARDS
    const allHazards = ['cyclone', 'flood', 'drought', 'heatwave', 'lightning', 'landslide', 'storm_surge', 'fire'];
    allHazards.forEach(hazard => {
        if (data[hazard]) {
            updateRiskCard(hazard, data[hazard]);
        }
    });

    // 4. Weather Conditions
    renderWeatherGrid(data.current_weather);

    // Scroll to results
    document.getElementById('results').scrollIntoView({ behavior: 'smooth' });
}

function renderThreatBanner(data) {
    const banner = document.getElementById('primaryThreat');
    if (!banner) return;

    const threat = (data.primary_threat || 'Unknown').toUpperCase();
    const risk = data.overall_risk_level || 'LOW';

    const colors = { 'HIGH': '#ff5252', 'MEDIUM': '#ffa726', 'LOW': '#66bb6a' };
    const bannerColor = colors[risk] || colors['LOW'];

    const overrideNote = data.override_applied === true
        ? `<span class="override-note" style="font-size: 12px; color: #94A3B8;">Risk level adjusted from ${escapeHtml(data.pre_override_risk_level)} to ${escapeHtml(data.overall_risk_level)} by exposure/vulnerability weighting.</span>`
        : '';

    banner.style.borderLeft = `8px solid ${bannerColor}`;
    banner.innerHTML = `
        <div class="banner-content" style="display: flex; flex-direction: column; gap: 5px;">
            <span class="banner-main" style="font-size: 18px; font-weight: 800;">PRIMARY THREAT DETECTED: <strong style="color: ${bannerColor}; text-shadow: 0 0 10px ${bannerColor}44;">${escapeHtml(threat)}</strong></span>
            <span class="banner-sub" style="font-size: 13px; color: #a8b3cf;">Strategic Confidence Level: <strong>${escapeHtml(risk)} ALERT</strong></span>
            ${overrideNote}
        </div>
    `;
}

function _primaryIconSvg(kind) {
    const common = 'viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"';
    if (kind === 'cyclone') {
        return `<svg ${common}><path d="M17.7 7.7a2.5 2.5 0 1 1 1.8 4.3H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/><path d="M12.6 19.4A2 2 0 1 0 14 16H2"/></svg>`;
    }
    if (kind === 'flood' || kind === 'storm_surge') {
        return `<svg ${common}><path d="M2 6c.6.5 1.2 1 2.5 1C7 7 7 5 9.5 5c2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/><path d="M2 12c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/><path d="M2 18c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/></svg>`;
    }
    if (kind === 'fire') {
        return `<svg ${common}><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>`;
    }
    if (kind === 'landslide') {
        return `<svg ${common}><path d="m8 3 4 8 5-5 5 15H2L8 3z"/></svg>`;
    }
    if (kind === 'alert') {
        return `<svg ${common}><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/></svg>`;
    }
    return `<svg ${common}><circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49"/><path d="M7.76 16.24a6 6 0 0 1 0-8.49"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/><path d="M4.93 19.07a10 10 0 0 1 0-14.14"/></svg>`;
}

function _formatStormCategory(category) {
    if (typeof category === 'number') return `Category ${category} `;
    if (category === 'TD' || category === 'TS') return `${category} `;
    return '';
}

function _formatFeedHeadline(hazard, entry, cycloneData, ruleData) {
    const src = entry.source || 'FEED';
    const conf = entry.confidence || 'unavailable';
    const d = entry.data;

    if (hazard === 'landslide' && (conf === 'unavailable' || !d)) {
        return 'NASA LHASA v2: LHASA unavailable (sync via fetch_lhasa.py)';
    }

    if (conf === 'unavailable' || !d) {
        return `${src}: feed unavailable — rule check only`;
    }

    if (hazard === 'cyclone') {
        if (!d.nearest_storm_name) {
            return 'GDACS: No active tropical storms within 1000 km';
        }
        const cat = _formatStormCategory(d.category);
        const dist = d.distance_km != null ? ` — ${d.distance_km} km` : '';
        const wind = d.max_wind_kmh != null ? `, wind ${d.max_wind_kmh} km/h` : '';
        const alert = d.alert_level ? `, alert ${d.alert_level}` : '';
        const cone = d.cone_includes_location ? ' — your location is in the forecast cone' : '';
        return `GDACS: ${cat}${d.nearest_storm_name}${dist}${wind}${alert}${cone}`;
    }

    if (hazard === 'flood') {
        const st = d.glofas_status || 'NORMAL';
        const flow = d.discharge_cumecs != null ? ` — river discharge ${Number(d.discharge_cumecs).toFixed(1)} m³/s` : '';
        const ratio = (st === 'DANGER' || st === 'ALERT') && d.ratio_vs_baseline != null
            ? ` (${d.ratio_vs_baseline}x baseline)`
            : '';
        return `GloFAS: ${st}${flow}${ratio}`;
    }

    if (hazard === 'fire') {
        const count = Number(d.hotspot_count || 0);
        const radius = d.radius_km != null ? d.radius_km : 50;
        if (count > 0) {
            const noun = count === 1 ? 'hotspot' : 'hotspots';
            const nearest = d.nearest_hotspot_km != null ? ` (nearest ${d.nearest_hotspot_km} km)` : '';
            return `NASA FIRMS: ${count} ${noun} within ${radius} km${nearest}`;
        }
        return `NASA FIRMS: 0 hotspots within ${radius} km`;
    }

    if (hazard === 'storm_surge') {
        const elev = d.coastal_elevation_m != null ? `, coastal elevation ${d.coastal_elevation_m} m` : '';
        if (!d.nearest_storm_name) {
            return `GDACS: No active tropical storms within 1000 km${elev}`;
        }
        const cat = _formatStormCategory(cycloneData && cycloneData.category);
        const dist = d.distance_km != null ? ` — ${d.distance_km} km` : '';
        const cone = d.in_cone ? ' — in forecast cone' : '';
        return `GDACS: ${cat}${d.nearest_storm_name}${dist}${elev}${cone}`;
    }

    if (hazard === 'landslide') {
        const prob = d.probability != null ? Number(d.probability).toFixed(2) : 'n/a';
        const riskCls = d.risk_class || 'UNKNOWN';
        const dt = d.date ? `, date ${d.date}` : '';
        const lhasaOverride = Boolean(
            ruleData && (ruleData.method === 'external_ml' || ruleData.lhasa_applied === true)
        );
        const overrideTag = lhasaOverride ? ' — external ML override' : '';
        return `NASA LHASA v2 (XGBoost NRT): p=${prob}, risk ${riskCls}${dt}${overrideTag}`;
    }

    return `${src}: ${conf}`;
}

function _formatSupportingRuleLine(hazard, ruleData, feedConf) {
    const score = ruleData && typeof ruleData.confidence === 'number'
        ? ruleData.confidence.toFixed(2)
        : '0.00';
    if (hazard === 'landslide' && ruleData && (ruleData.method === 'external_ml' || ruleData.lhasa_applied === true)) {
        return `External ML override active (NASA LHASA v2 XGBoost NRT); local slope/soil/rainfall rule check supporting (score ${score})`;
    }
    if (feedConf === 'unavailable') {
        return `Local rule check: no feed data — rule score is the sole signal (confidence ${score})`;
    }
    const reasons = ruleData && Array.isArray(ruleData.reasons) && ruleData.reasons.length > 0
        ? ruleData.reasons[0]
        : 'nominal local thresholds';
    return `Local rule check: ${reasons} (supporting confidence ${score})`;
}

function renderOfficialAlerts(officialAlerts) {
    let panel = document.getElementById('officialAlertsPanel');
    if (!panel) {
        const anchor = document.getElementById('primaryPredictionPanel')
            || document.querySelector('#results .risk-grid')
            || document.querySelector('.risk-grid');
        if (!anchor || !anchor.parentNode) return;
        panel = document.createElement('section');
        panel.id = 'officialAlertsPanel';
        panel.className = 'official-alerts-panel';
        panel.setAttribute('style', 'display:none;margin:0 0 20px 0;');
        anchor.parentNode.insertBefore(panel, anchor);
    }

    const alerts = officialAlerts && Array.isArray(officialAlerts.matched_alerts)
        ? officialAlerts.matched_alerts
        : [];
    if (!officialAlerts || officialAlerts.status !== 'ok' || alerts.length === 0) {
        panel.style.display = 'none';
        panel.innerHTML = '';
        return;
    }

    const sevStyles = {
        Extreme: { color: '#EF4444', border: 'rgba(239, 68, 68, 0.50)', bg: 'rgba(239, 68, 68, 0.14)' },
        Severe: { color: '#EF4444', border: 'rgba(239, 68, 68, 0.40)', bg: 'rgba(239, 68, 68, 0.12)' },
        Moderate: { color: '#F59E0B', border: 'rgba(245, 158, 11, 0.40)', bg: 'rgba(245, 158, 11, 0.12)' },
        Minor: { color: '#00E5FF', border: 'rgba(0, 229, 255, 0.35)', bg: 'rgba(0, 229, 255, 0.08)' },
    };

    const itemsHtml = alerts.map(a => {
        const title = escapeHtml(a.headline || a.event || 'Official Alert');
        const eventName = escapeHtml(a.event || 'Advisory');
        const severity = escapeHtml(a.severity || 'Unknown');
        const locality = escapeHtml(a.area_desc || 'Location matched');
        const expires = escapeHtml(a.expires || 'unspecified');
        const st = sevStyles[a.severity] || { color: '#F59E0B', border: 'rgba(245, 158, 11, 0.35)', bg: 'rgba(245, 158, 11, 0.10)' };
        return `
            <div class="official-alert-item" style="padding:10px 12px;border:1px solid #334155;border-radius:6px;background:rgba(15,23,42,0.9);">
                <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px;">
                    <span style="font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:13px;color:#F8FAFC;">${title}</span>
                    <span style="font-family:'JetBrains Mono',monospace;font-size:10px;text-transform:uppercase;color:${st.color};background:${st.bg};border:1px solid ${st.border};padding:2px 7px;border-radius:3px;">${severity}</span>
                </div>
                <div style="font-family:'Inter',sans-serif;font-size:12px;color:#CBD5E1;line-height:1.45;">Event: ${eventName} &bull; Locality: ${locality}</div>
                <div style="font-family:'JetBrains Mono',monospace;font-size:11px;color:#94A3B8;margin-top:4px;">Expires: ${expires}</div>
            </div>
        `;
    }).join('');

    const sourceLabel = escapeHtml(officialAlerts.source || 'NDMA SACHET (CAP v1.2)');
    panel.innerHTML = `
        <div style="background:#0F172A;border:1px solid rgba(239, 68, 68, 0.45);border-radius:8px;padding:14px 18px;">
            <div style="display:flex;align-items:center;gap:8px;color:#EF4444;margin-bottom:10px;">
                ${_primaryIconSvg('alert')}
                <h3 style="margin:0;font-family:'Space Grotesk',sans-serif;font-size:14px;font-weight:700;letter-spacing:0.02em;color:#F8FAFC;">OFFICIAL ALERTS — ${sourceLabel}</h3>
                <span style="font-family:'JetBrains Mono',monospace;font-size:10px;color:#EF4444;border:1px solid rgba(239, 68, 68, 0.45);padding:1px 6px;border-radius:3px;">${escapeHtml(alerts.length)} active</span>
            </div>
            <div style="display:grid;grid-template-columns:1fr;gap:8px;">
                ${itemsHtml}
            </div>
        </div>
    `;
    panel.style.display = 'block';
}

function renderPrimaryPrediction(data) {
    let panel = document.getElementById('primaryPredictionPanel');
    if (!panel) {
        const grid = document.querySelector('#results .risk-grid') || document.querySelector('.risk-grid');
        if (!grid || !grid.parentNode) return;
        panel = document.createElement('section');
        panel.id = 'primaryPredictionPanel';
        panel.className = 'primary-prediction-panel';
        panel.setAttribute('style', 'display:none;margin:0 0 20px 0;');
        grid.parentNode.insertBefore(panel, grid);
    }

    const pp = data && data.primary_predictor;
    if (!pp || typeof pp !== 'object') {
        panel.style.display = 'none';
        panel.innerHTML = '';
        return;
    }

    const confStyles = {
        high: { color: '#10B981', border: 'rgba(16, 185, 129, 0.40)', bg: 'rgba(16, 185, 129, 0.12)', label: 'high' },
        medium: { color: '#F59E0B', border: 'rgba(245, 158, 11, 0.40)', bg: 'rgba(245, 158, 11, 0.12)', label: 'medium' },
        low: { color: '#94A3B8', border: '#334155', bg: 'rgba(148, 163, 184, 0.10)', label: 'low' },
        unavailable: { color: '#EF4444', border: 'rgba(239, 68, 68, 0.40)', bg: 'rgba(239, 68, 68, 0.10)', label: 'unavailable' },
    };

    const labels = {
        cyclone: 'Cyclone',
        flood: 'Flood',
        fire: 'Wildfire',
        storm_surge: 'Storm Surge',
        landslide: 'Landslide',
    };

    const cycloneData = pp.cyclone && pp.cyclone.data ? pp.cyclone.data : null;
    const rowsHtml = ['cyclone', 'flood', 'fire', 'storm_surge', 'landslide']
        .filter(h => pp[h])
        .map(h => {
            const entry = pp[h];
            const conf = entry.confidence || 'unavailable';
            const st = confStyles[conf] || confStyles.unavailable;
            const ruleData = data[h];
            const src = escapeHtml(entry.source || 'FEED');
            const tech = entry.technology && typeof entry.technology === 'object' ? entry.technology : null;
            const headline = tech && tech.upstream_chain
                ? escapeHtml(tech.upstream_chain)
                : escapeHtml(_formatFeedHeadline(h, entry, cycloneData, ruleData));
            const liveSignalHtml = tech && tech.upstream_chain
                ? `<div class="primary-feed-signal" style="font-family:'JetBrains Mono',monospace;font-size:11px;color:#CBD5E1;margin-top:3px;line-height:1.4;">${escapeHtml(_formatFeedHeadline(h, entry, cycloneData, ruleData))}</div>`
                : '';
            const ruleLine = escapeHtml(_formatSupportingRuleLine(h, ruleData, conf));
            const isLhasaOverride = h === 'landslide' && ruleData
                && (ruleData.method === 'external_ml' || ruleData.lhasa_applied === true);
            const overrideBadge = isLhasaOverride
                ? `<span class="external-ml-override-badge" style="font-family:'JetBrains Mono',monospace;text-transform:uppercase;font-size:10px;letter-spacing:0.05em;color:#F59E0B;border:1px solid rgba(245,158,11,0.45);background:rgba(245,158,11,0.10);padding:1px 5px;border-radius:3px;">external ML override</span>`
                : '';

            return `
                <div class="primary-feed-row" data-hazard="${h}" style="padding:12px 14px;border:1px solid #334155;border-radius:6px;background:#0F172A;transition:border-color 0.2s cubic-bezier(0.16, 1, 0.3, 1);">
                    <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px;margin-bottom:6px;">
                        <div style="display:flex;align-items:center;flex-wrap:wrap;gap:8px;">
                            <span style="color:#00E5FF;display:inline-flex;align-items:center;">${_primaryIconSvg(h)}</span>
                            <span style="font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:14px;color:#F8FAFC;">${labels[h]}</span>
                            <span class="primary-feed-source" style="font-family:'JetBrains Mono',monospace;font-size:10px;letter-spacing:0.03em;color:#94A3B8;border:1px solid #334155;padding:1px 6px;border-radius:3px;">via ${src}</span>
                            <span class="primary-feed-badge" style="font-family:'JetBrains Mono',monospace;text-transform:uppercase;font-size:10px;letter-spacing:0.05em;color:#00E5FF;border:1px solid #00E5FF;padding:1px 5px;border-radius:3px;">primary</span>
                            ${overrideBadge}
                        </div>
                        <span class="primary-confidence-tag" style="font-family:'JetBrains Mono',monospace;font-size:11px;text-transform:uppercase;color:${st.color};background:${st.bg};border:1px solid ${st.border};padding:2px 8px;border-radius:3px;">${st.label}</span>
                    </div>
                    <div class="primary-feed-headline" style="font-family:'Inter',sans-serif;font-size:14px;font-weight:500;color:#F8FAFC;line-height:1.45;">${headline}</div>
                    ${liveSignalHtml}
                    <div class="supporting-rule-line" style="font-family:'Inter',sans-serif;font-size:12px;color:#94A3B8;margin-top:4px;line-height:1.4;">${ruleLine}</div>
                </div>
            `;
        })
        .join('');

    if (!rowsHtml) {
        panel.style.display = 'none';
        panel.innerHTML = '';
        return;
    }

    panel.innerHTML = `
        <div style="background:#0F172A;border:1px solid #334155;border-radius:8px;padding:16px 20px;">
            <div style="display:flex;align-items:flex-start;justify-content:space-between;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
                <div>
                    <div style="display:flex;align-items:center;gap:8px;color:#00E5FF;">
                        ${_primaryIconSvg('header')}
                        <h3 style="margin:0;font-family:'Space Grotesk',sans-serif;font-size:15px;font-weight:700;letter-spacing:0.02em;color:#F8FAFC;text-align:left;">PRIMARY PREDICTION — TECHNOLOGY CHAIN &amp; EXTERNAL FEEDS</h3>
                    </div>
                    <p style="margin:4px 0 0 0;font-family:'Inter',sans-serif;font-size:12px;color:#94A3B8;text-align:left;">Sensing machines and upstream models lead each row; agency provenance appears in a secondary badge. ORION consumes external feeds and runs local rule/exposure overlays.</p>
                </div>
            </div>
            <div style="display:grid;grid-template-columns:1fr;gap:10px;">
                ${rowsHtml}
            </div>
        </div>
    `;
    panel.style.display = 'block';
}

let _watchmanAbortCtrl = null;

async function renderWatchmanPanel(lat, lon) {
    const panel = document.getElementById('watchmanPanel');
    const chipsEl = document.getElementById('watchmanChips');
    const driversEl = document.getElementById('watchmanDrivers');
    const healthEl = document.getElementById('watchmanDataHealth');
    const noteEl = document.getElementById('watchmanNote');
    const refreshBtn = document.getElementById('watchmanRefreshBtn');
    if (!panel || !chipsEl || !driversEl || !healthEl || !noteEl) return;

    const latNum = parseFloat(lat);
    const lonNum = parseFloat(lon);
    if (!Number.isFinite(latNum) || !Number.isFinite(lonNum)) {
        panel.style.display = 'none';
        return;
    }

    if (refreshBtn && !refreshBtn.dataset.bound) {
        refreshBtn.dataset.bound = 'true';
        refreshBtn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            const curLat = panel.dataset.lat;
            const curLon = panel.dataset.lon;
            if (curLat && curLon) renderWatchmanPanel(curLat, curLon);
        });
    }

    panel.dataset.lat = String(latNum);
    panel.dataset.lon = String(lonNum);
    panel.style.display = 'block';
    chipsEl.innerHTML = '<div class="wm-status-msg">Checking seasonal baselines &amp; feed health...</div>';
    driversEl.innerHTML = '';
    healthEl.innerHTML = '';

    if (_watchmanAbortCtrl) {
        try { _watchmanAbortCtrl.abort(); } catch (_) {}
    }
    const controller = new AbortController();
    _watchmanAbortCtrl = controller;
    const timeoutId = setTimeout(() => controller.abort(), 15000);

    try {
        const resp = await fetch(
            `${API_BASE_URL}/watchman?lat=${encodeURIComponent(latNum)}&lon=${encodeURIComponent(lonNum)}&years=5`,
            { signal: controller.signal }
        );
        clearTimeout(timeoutId);
        if (controller !== _watchmanAbortCtrl) return;

        if (resp.status === 429) {
            chipsEl.innerHTML = '<div class="wm-status-msg wm-unavailable">Too many requests &mdash; retry shortly</div>';
            return;
        }
        if (!resp.ok) {
            chipsEl.innerHTML = '<div class="wm-status-msg wm-unavailable">Watchman unavailable (feed/collection error)</div>';
            return;
        }

        const report = await resp.json();
        if (!report || typeof report !== 'object' || !report.hazards || typeof report.hazards !== 'object') {
            panel.style.display = 'none';
            return;
        }

        const hazardLabels = {
            cyclone: 'Cyclone',
            flood: 'Flood',
            fire: 'Wildfire',
            landslide: 'Landslide',
            storm_surge: 'Storm Surge',
            heatwave: 'Heatwave',
            drought: 'Drought',
            lightning: 'Lightning',
        };
        const orderedHazards = ['cyclone', 'flood', 'fire', 'landslide', 'storm_surge', 'heatwave', 'drought', 'lightning'];
        const statusClassMap = {
            NORMAL: 'wm-normal',
            ELEVATED: 'wm-elevated',
            EXTREME: 'wm-extreme',
            UNAVAILABLE: 'wm-unavailable',
        };

        chipsEl.innerHTML = orderedHazards.map((key) => {
            const entry = report.hazards[key] || { status: 'UNAVAILABLE', drivers: [] };
            const status = String(entry.status || 'UNAVAILABLE').toUpperCase();
            const cls = statusClassMap[status] || 'wm-unavailable';
            return `<div class="wm-chip">
                <span class="wm-chip-name">${escapeHtml(hazardLabels[key] || key)}</span>
                <span class="wm-pill ${cls}">${escapeHtml(status)}</span>
            </div>`;
        }).join('');

        const driverLines = [];
        for (const key of orderedHazards) {
            const entry = report.hazards[key];
            if (!entry) continue;
            const status = String(entry.status || 'UNAVAILABLE').toUpperCase();
            const rawDrivers = Array.isArray(entry.drivers) ? entry.drivers : [];
            if (status === 'NORMAL' || rawDrivers.length === 0) continue;
            const limit = status === 'UNAVAILABLE' ? 1 : 2;
            for (const text of rawDrivers.slice(0, limit)) {
                driverLines.push(
                    `<div class="wm-driver"><span class="wm-driver-key">${escapeHtml(hazardLabels[key] || key)}</span> ${escapeHtml(text)}</div>`
                );
            }
        }
        driversEl.innerHTML = driverLines.length
            ? driverLines.join('')
            : '<div class="wm-driver wm-driver-calm">All available signals within seasonal norms.</div>';

        const health = report.data_health && typeof report.data_health === 'object' ? report.data_health : {};
        const healthParts = Object.entries(health).map(([src, state]) => {
            const s = String(state || 'unavailable').toLowerCase();
            const cls = s === 'ok' ? 'wm-h-ok' : (s === 'stale' ? 'wm-h-stale' : 'wm-h-unavail');
            return `<span class="wm-h-item">${escapeHtml(src)} <strong class="${cls}">${escapeHtml(s)}</strong></span>`;
        });
        healthEl.innerHTML = healthParts.length
            ? `<span class="wm-health-label">feeds:</span> ${healthParts.join(' &middot; ')}`
            : '';

        const expBadge = report.experimental ? ' [experimental: true]' : '';
        noteEl.textContent = `${report.note || 'Statistical anomaly monitor — not a validated disaster forecast.'}${expBadge}`;
    } catch (err) {
        clearTimeout(timeoutId);
        if (controller !== _watchmanAbortCtrl) return;
        const msg = err && err.name === 'AbortError'
            ? 'Watchman unavailable (request timeout)'
            : 'Watchman unavailable (feed/collection error)';
        chipsEl.innerHTML = `<div class="wm-status-msg wm-unavailable">${escapeHtml(msg)}</div>`;
    }
}

function renderTechnologyChainPanel(hazardTech) {
    const body = document.getElementById('technologyChainBody');
    const panel = document.getElementById('technologyChainPanel');
    if (!panel || !body) return;

    if (!hazardTech || typeof hazardTech !== 'object') {
        panel.style.display = 'none';
        body.innerHTML = '';
        return;
    }

    const order = ['cyclone', 'storm_surge', 'flood', 'fire', 'landslide', 'heatwave', 'drought', 'lightning'];
    const labels = {
        cyclone: 'Cyclone',
        storm_surge: 'Storm Surge',
        flood: 'Flood',
        fire: 'Wildfire',
        landslide: 'Landslide',
        heatwave: 'Heatwave',
        drought: 'Drought',
        lightning: 'Lightning',
    };

    const rowsHtml = order
        .filter(h => hazardTech[h])
        .map(h => {
            const meta = hazardTech[h];
            const machines = Array.isArray(meta.machines) ? meta.machines.join(', ') : '';
            const processing = meta.processing || '';
            const consumes = meta.orion_consumes || '';
            const prov = meta.provenance_label || '';
            return `
                <div style="padding:10px 12px;border:1px solid #334155;border-radius:6px;background:#0F172A;">
                    <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:6px;margin-bottom:4px;">
                        <span style="font-family:'Space Grotesk',sans-serif;font-weight:700;font-size:13px;color:#F8FAFC;">${escapeHtml(labels[h] || h)}</span>
                        <span style="font-family:'JetBrains Mono',monospace;font-size:10px;color:#94A3B8;border:1px solid #334155;padding:1px 6px;border-radius:3px;">via ${escapeHtml(prov)}</span>
                    </div>
                    <div style="font-family:'Inter',sans-serif;font-size:12px;color:#CBD5E1;line-height:1.45;">
                        <strong style="color:#F8FAFC;">${escapeHtml(labels[h] || h)}</strong> | ${escapeHtml(machines)} &rarr; ${escapeHtml(processing)} &rarr; ${escapeHtml(consumes)}
                    </div>
                </div>
            `;
        })
        .join('');

    body.innerHTML = rowsHtml;
    panel.style.display = rowsHtml ? 'block' : 'none';
}

function updateRiskCard(type, riskData) {
    const badge = document.getElementById(`${type}RiskBadge`);
    const confNum = document.getElementById(`${type}ConfidenceNum`);
    const confFill = document.getElementById(`${type}ConfidenceFill`);
    const factorList = document.getElementById(`${type}Factors`);

    if (!riskData) return;
    const confidence = Math.round((riskData.confidence || 0) * 100);

    const colors = { 'HIGH': '#ff5252', 'MEDIUM': '#ffa726', 'LOW': '#66bb6a' };
    const riskColor = colors[riskData.risk_level] || colors['LOW'];

    if (badge) {
        badge.innerText = riskData.risk_level || 'LOW';
        badge.className = `risk-badge ${(riskData.risk_level || 'LOW').toLowerCase()}`;
    }

    const card = badge ? badge.closest('.risk-card-detailed') : null;
    const titleEl = card ? card.querySelector('.header-left h3') : null;
    if (titleEl) {
        const existingBadge = titleEl.querySelector('.experimental-badge');
        if (riskData.experimental === true) {
            if (!existingBadge) {
                const expSpan = document.createElement('span');
                expSpan.className = 'experimental-badge';
                expSpan.textContent = 'EXPERIMENTAL';
                expSpan.setAttribute('style', "font-size:10px;font-family:'JetBrains Mono',monospace;color:#94A3B8;border:1px solid #334155;padding:1px 5px;border-radius:3px;margin-left:6px;");
                titleEl.appendChild(expSpan);
            }
        } else if (existingBadge) {
            existingBadge.remove();
        }
    }

    if (type === 'landslide' && (riskData.method === 'external_ml' || riskData.lhasa_applied === true)) {
        const metaEl = document.getElementById('landslideModelMeta');
        if (metaEl) {
            metaEl.textContent = 'External ML override: NASA LHASA v2 (XGBoost NRT)';
            metaEl.style.color = '#F59E0B';
        }
    }

    if (confNum) {
        confNum.innerText = `${confidence}%`;
        confNum.style.color = riskColor;
        confNum.style.fontWeight = 'bold';
    }
    if (confFill) {
        confFill.style.width = `${confidence}%`;
        confFill.style.backgroundColor = riskColor;
        confFill.style.boxShadow = `0 0 10px ${riskColor}44`;
    }

    // Factors (Reasoning)
    if (factorList) {
        factorList.innerHTML = (riskData.reasons || []).map(r => `
            <div class="factor-item">
                <span class="factor-bullet">•</span>
                <span class="factor-text">${r}</span>
            </div>
        `).join('');
    }

    // Breakdown Bars
    const satVal = Math.round((riskData.satellite_contribution !== undefined ? riskData.satellite_contribution : 0.40) * 100);
    const weatherVal = Math.round((riskData.weather_contribution !== undefined ? riskData.weather_contribution : 0.60) * 100);


    const satBar = document.getElementById(`${type}SatelliteBar`);
    const satValue = document.getElementById(`${type}SatelliteValue`);
    const weatherBar = document.getElementById(`${type}WeatherBar`);
    const weatherValue = document.getElementById(`${type}WeatherValue`);

    if (satBar) {
        satBar.style.width = `${satVal}%`;
        satBar.style.backgroundColor = '#4ecdc4';
        satBar.style.boxShadow = '0 0 10px rgba(78, 205, 196, 0.3)';
    }
    if (satValue) {
        satValue.innerText = `${satVal}%`;
        satValue.style.color = '#4ecdc4';
        satValue.style.fontWeight = 'bold';
    }
    if (weatherBar) {
        weatherBar.style.width = `${weatherVal}%`;
        weatherBar.style.backgroundColor = '#ff6b6b';
        weatherBar.style.boxShadow = '0 0 10px rgba(255, 107, 107, 0.3)';
    }
    if (weatherValue) {
        weatherValue.innerText = `${weatherVal}%`;
        weatherValue.style.color = '#ff6b6b';
        weatherValue.style.fontWeight = 'bold';
    }
}

async function loadVerifiedModelMetrics() {
    try {
        const res = await fetch(`${API_BASE_URL}/models/metrics`);
        if (!res.ok) return;
        const metrics = await res.json();
        const hazards = metrics.hazards || {};

        Object.entries(hazards).forEach(([hazard, m]) => {
            const metaEl = document.getElementById(`${hazard}ModelMeta`);
            if (!metaEl) return;

            if (m.pr_auc === null || m.method === 'rule' || typeof m.pr_auc !== 'number') {
                let text = 'Experimental Rule Engine';
                const ret = m.ml_retirement || {};
                if (typeof ret.pr_auc === 'number' && !ret.structural_assumption) {
                    text += ` • Historical diagnostic AP ${(ret.pr_auc * 100).toFixed(1)}%`;
                } else if (ret.structural_assumption) {
                    text += ' • Feeds + Rules (Experimental)';
                }
                if (m.experimental) {
                    text += ' • [EXPERIMENTAL]';
                }
                metaEl.textContent = text;
                metaEl.style.color = '#94A3B8';
                return;
            }

            const prPct = (m.pr_auc * 100).toFixed(1);
            const recPct = (m.recall * 100).toFixed(1);
            const brier = typeof m.brier_score === 'number' ? m.brier_score.toFixed(3) : '--';
            const expTag = m.experimental ? ' [EXPERIMENTAL]' : '';
            metaEl.textContent = `PR-AUC: ${prPct}% | Recall: ${recPct}% | Brier: ${brier}${expTag}`;
            metaEl.style.color = m.experimental ? '#f59e0b' : '#00e5ff';
        });

        const hasActiveMl = Object.values(hazards).some(m => typeof m.pr_auc === 'number' && m.method !== 'rule');
        if (hasActiveMl) {
            const bannerDesc = document.getElementById('provenanceBannerDesc');
            if (bannerDesc && metrics.test_period) {
                bannerDesc.textContent = `Temporal holdout (${metrics.test_period}, ${(metrics.test_samples || 0).toLocaleString()} observations) over ${metrics.train_period || 'historical'} ERA5 training data`;
            }
            const statCount = document.getElementById('provenanceStationCount');
            const statSub = document.getElementById('provenanceStationSub');
            if (statCount && metrics.feature_count) {
                statCount.textContent = `${metrics.feature_count} Features`;
            }
            if (statSub && metrics.train_samples) {
                statSub.textContent = `${metrics.train_samples.toLocaleString()} Train Rows`;
            }
        }
    } catch (err) {
        console.warn('[ORION] Unable to load verified model metrics:', err);
    }
}

function renderWeatherGrid(w) {
    const grid = document.getElementById('weatherGrid');
    if (!grid) return;

    const weather = w || {};
    const slopeText = weather.slope_available && weather.slope_deg != null
        ? `${Number(weather.slope_deg).toFixed(1)}°`
        : 'Unavailable';
    const elevText = weather.elevation != null ? `${Math.round(weather.elevation)} m` : '--';

    const svgIcons = {
        temp: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#f59e0b" stroke-width="2"><path d="M14 4v10.54a4 4 0 1 1-4 0V4a2 2 0 0 1 4 0Z"/></svg>',
        humidity: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#00e5ff" stroke-width="2"><path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/></svg>',
        wind: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="2"><path d="M17.7 7.7a2.5 2.5 0 1 1 1.8 4.3H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/><path d="M12.6 19.4A2 2 0 1 0 14 16H2"/></svg>',
        pressure: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2"><path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/></svg>',
        slope: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#10b981" stroke-width="2"><path d="m8 3 4 8 5-5 5 15H2L8 3z"/></svg>',
        elevation: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#cbd5e1" stroke-width="2"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>'
    };

    const items = [
        { label: 'Surface Temp', val: `${weather.temperature ?? '??'}°C`, icon: svgIcons.temp },
        { label: 'Relative Humidity', val: `${weather.humidity ?? '??'}%`, icon: svgIcons.humidity },
        { label: 'Wind Velocity', val: `${weather.wind_speed ?? '??'} km/h`, icon: svgIcons.wind },
        { label: 'Barometric Pres', val: `${weather.pressure ?? '??'} hPa`, icon: svgIcons.pressure },
        { label: `Terrain Slope (${weather.terrain_source || 'DEM'})`, val: slopeText, icon: svgIcons.slope },
        { label: 'Elevation', val: elevText, icon: svgIcons.elevation }
    ];

    grid.innerHTML = items.map(i => `
        <div class="weather-card-mini">
            <span class="w-icon">${i.icon}</span>
            <div class="w-info">
                <span class="w-label">${i.label}</span>
                <span class="w-val">${i.val}</span>
            </div>
        </div>
    `).join('');
}

function exportResults() {
    alert("Strategic Report exported as PDF. Link sent to mission control.");
}

// ================================================
//  Google Maps Style Search for Prediction Page
// ================================================

let predictionSearchTimeout = null;

async function handlePredictionSearch(event) {
    const query = event.target.value.trim();
    const suggestionsBox = document.getElementById('predictionSuggestions');

    // If Enter key, search immediately
    if (event.key === 'Enter' && query) {
        await searchAndSelectLocation(query);
        suggestionsBox.style.display = 'none';
        return;
    }

    // Clear previous timeout
    if (predictionSearchTimeout) clearTimeout(predictionSearchTimeout);

    if (query.length < 2) {
        suggestionsBox.style.display = 'none';
        return;
    }

    // Debounce
    predictionSearchTimeout = setTimeout(() => fetchPredictionSuggestions(query), 300);
}

async function fetchPredictionSuggestions(query) {
    const suggestionsBox = document.getElementById('predictionSuggestions');

    // Show loading
    suggestionsBox.innerHTML = `
        <div style="padding: 15px; text-align: center; color: #a8b3cf;">
            <div class="loading-spinner" style="margin: 0 auto 10px; width: 20px; height: 20px;"></div>
            Searching...
        </div>
    `;
    suggestionsBox.style.display = 'block';

    try {
        const response = await fetch(
            `https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(query)}&format=json&limit=6&addressdetails=1`,
            { headers: { 'User-Agent': 'ORION-DisasterAlertSystem/1.0' } }
        );

        const results = await response.json();

        if (results.length === 0) {
            suggestionsBox.innerHTML = `
                <div style="padding: 15px; text-align: center; color: #6b7a99;">
                    No location found for "${escapeHtml(query)}"
                </div>
            `;
            return;
        }

        suggestionsBox.innerHTML = results.map(r => {
            const name = r.address?.city || r.address?.town || r.address?.village || r.address?.county || r.address?.state || 'Location';
            return `
                <div class="pred-suggestion" 
                     data-pred-action="select-search" data-lat="${escapeHtml(r.lat)}" data-lon="${escapeHtml(r.lon)}" data-name="${escapeHtml(name)}"
                     style="padding: 12px 15px; cursor: pointer; border-bottom: 1px solid rgba(255,255,255,0.05); transition: background 0.2s;"
                     onmouseenter="this.style.background='rgba(102,126,234,0.1)'"
                     onmouseleave="this.style.background='transparent'">
                    <div style="display: flex; align-items: center; gap: 10px;">
                        <span style="font-size: 18px;"></span>
                        <div>
                            <div style="color: white; font-weight: 600;">${escapeHtml(name)}</div>
                            <div style="color: #6b7a99; font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 350px;">${escapeHtml(r.display_name)}</div>
                        </div>
                    </div>
                </div>
            `;
        }).join('');

    } catch (error) {
        suggestionsBox.innerHTML = `
            <div style="padding: 15px; text-align: center; color: #ff5722;">
                Search failed. Please try again.
            </div>
        `;
    }
}

function selectSearchResult(lat, lon, name) {
    // Fill everything and run
    fillPredictionInputs(lat, lon, name);

    // Hide suggestions
    const suggestions = document.getElementById('predictionSuggestions');
    if (suggestions) suggestions.style.display = 'none';
}

async function searchAndSelectLocation(query) {
    try {
        const response = await fetch(
            `https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(query)}&format=json&limit=1`,
            { headers: { 'User-Agent': 'ORION-DisasterAlertSystem/1.0' } }
        );

        const results = await response.json();

        if (results.length > 0) {
            const r = results[0];
            const name = r.address?.city || r.address?.town || r.address?.village || query;
            selectSearchResult(parseFloat(r.lat), parseFloat(r.lon), name);
        } else {
            alert(`Location "${query}" not found. Try a different name.`);
        }
    } catch (error) {
        alert('Search failed. Please try again.');
    }
}

async function usePredictionGPS() {
    async function applyCoords(lat, lon, fallbackName) {
        try {
            const response = await fetch(`/api/geolocation/reverse?lat=${lat}&lon=${lon}`);
            if (response.ok) {
                const data = await response.json();
                const name = data.name || fallbackName || 'Current Location';
                const input = document.getElementById('predictionSearchInput');
                if (input) input.value = name;
                selectSearchResult(lat, lon, name);
                return;
            }
        } catch (e) { }
        const input = document.getElementById('predictionSearchInput');
        if (input) input.value = fallbackName || `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
        selectSearchResult(lat, lon, fallbackName || 'Current Location');
    }

    async function fallbackToNetwork() {
        try {
            const res = await fetch('/api/geolocation/detect');
            if (res.ok) {
                const data = await res.json();
                if (data.latitude && data.longitude) {
                    applyCoords(data.latitude, data.longitude, data.city || 'Detected Location');
                    return;
                }
            }
        } catch (e) { }
        applyCoords(20.2961, 85.8245, 'Bhubaneswar');
    }

    if (navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(
            async (position) => {
                const lat = position.coords.latitude;
                const lon = position.coords.longitude;
                applyCoords(lat, lon);
            },
            (error) => {
                console.warn('Browser GPS unavailable, falling back to server detection:', error);
                fallbackToNetwork();
            },
            { enableHighAccuracy: true, timeout: 4000, maximumAge: 30000 }
        );
    } else {
        fallbackToNetwork();
    }
}

// Close suggestions when clicking outside
document.addEventListener('click', (e) => {
    if (!e.target.closest('.search-box')) {
        const suggestions = document.getElementById('predictionSuggestions');
        if (suggestions) suggestions.style.display = 'none';
    }
});

// Show message when no location is selected
function showNoPredictionMessage() {
    const resultsSection = document.getElementById('results');
    const loadingSection = document.getElementById('loading');
    const resultLocation = document.getElementById('resultLocation');
    const resultTimestamp = document.getElementById('resultTimestamp');
    const primaryThreat = document.getElementById('primaryThreat');

    if (loadingSection) loadingSection.classList.add('hidden');
    if (resultsSection) resultsSection.classList.remove('hidden');

    if (resultLocation) resultLocation.innerText = 'No Location Selected';
    if (resultTimestamp) resultTimestamp.innerText = 'Please search for a location or use GPS';

    if (primaryThreat) {
        primaryThreat.innerHTML = `
            <div style="text-align: center; padding: 30px;">
                <div style="font-size: 48px; margin-bottom: 15px;"></div>
                <h3 style="color: #00f2ff; margin-bottom: 10px;">Ready for Analysis</h3>
                <p style="color: #a8b3cf;">Enter a location in the search box above, use GPS, or select a quick location to begin AI analysis.</p>
            </div>
        `;
    }
}

// Global error handler
window.addEventListener('error', (event) => {
    console.error("An unhandled error occurred:", event.error || event.message);
    // Optionally display a user-friendly message
    // alert("An unexpected error occurred. Please try again.");
});

// Check for deep links in URL
window.addEventListener('load', () => {
    loadVerifiedModelMetrics();
    if (typeof loadHistorySidebar === 'function') { // Defensive check
        loadHistorySidebar();
    }

    const params = new URLSearchParams(window.location.search);
    const lat = params.get('lat');
    const lon = params.get('lon');
    const name = params.get('name');

    console.log(" Deep Link Detection:", { lat, lon, name });

    const hasLat = lat !== null && lat !== undefined && lat !== 'undefined' && lat !== 'null' && lat !== '';
    const hasLon = lon !== null && lon !== undefined && lon !== 'undefined' && lon !== 'null' && lon !== '';

    if (hasLat && hasLon) {
        console.log(" Valid Mission Parameters found. Initializing Tactical Dashboard.");

        // Use the consolidated filler
        fillPredictionInputs(lat, lon, name || 'Target Zone');

        // Force scroll to top initially so they see the filling, then runPrediction will scroll to results
        window.scrollTo(0, 0);
    } else {
        console.log("ℹ️ No meaningful deep link found. Waiting for manual input.");
        showNoPredictionMessage();
    }
});

// Phase 1C: one-time event delegation for search suggestion rows
document.addEventListener('click', (e) => {
    const item = e.target.closest('[data-pred-action="select-search"]');
    if (!item) return;
    selectSearchResult(Number(item.dataset.lat), Number(item.dataset.lon), item.dataset.name);
});
