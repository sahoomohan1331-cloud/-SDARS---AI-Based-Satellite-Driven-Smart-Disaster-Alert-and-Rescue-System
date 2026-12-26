/**
 * ORION Dashboard Controller
 * Handles the Global AI Prediction Feed and Dynamic Locations
 */

document.addEventListener('DOMContentLoaded', () => {
    initDashboard();
    // Refresh feed every 30 seconds while tab is visible
    setInterval(() => {
        if (!document.hidden) loadGlobalFeed();
    }, 30000);
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) loadGlobalFeed();
    });
});

async function initDashboard() {
    initHeartbeatTechPopovers();
    await Promise.all([
        loadHazardTechnologyMetadata(),
        loadGlobalFeed(),
        loadMonitoredRegions(),
        updateKPICards(),
        loadRiverGaugesDashboard(),
        loadResourcesDashboard(),
        loadCrowdReportsDashboard()
    ]);

    // Proactive feedback for demo
    if (window.showSuccess) {
        showSuccess("Intelligence Hub Synchronized. System Heartbeat: OPTIMAL.");
    }
}

let _historyFetchPromise = null;
let _historyFetchTs = 0;
let _historyFetchData = null;

async function fetchSharedPredictionHistory(forceRefresh = false) {
    const now = Date.now();
    if (!forceRefresh && _historyFetchData && (now - _historyFetchTs) < 5000) {
        return _historyFetchData;
    }
    if (!forceRefresh && _historyFetchPromise) {
        return _historyFetchPromise;
    }
    _historyFetchPromise = (async () => {
        const response = await fetch(`${API_BASE_URL}/predictions/history?limit=100`);
        if (!response.ok) throw new Error("Feed Sync Failed");
        const data = await response.json();
        _historyFetchData = data;
        _historyFetchTs = Date.now();
        return data;
    })();
    try {
        return await _historyFetchPromise;
    } finally {
        _historyFetchPromise = null;
    }
}

async function loadGlobalFeed(forceRefresh = false) {
    const feedContainer = document.getElementById('globalPredictionFeed');
    if (!feedContainer) return;

    try {
        const history = (await fetchSharedPredictionHistory(forceRefresh)).slice(0, 50);

        if (history.length === 0) {
            feedContainer.innerHTML = `
                <div style="text-align: center; color: #6b7a99; padding: 40px;">
                    <p>No global predictions detected yet. Run a prediction to start the feed.</p>
                </div>`;
            return;
        }

        feedContainer.innerHTML = history.map(item => {
            const riskClass = item.overall_risk.toLowerCase();
            const time = new Date(item.timestamp).toLocaleString();

            return `
                <div class="feed-item" data-dash-action="view-detailed" data-name="${escapeHtml(item.name)}" data-lat="${escapeHtml(item.lat)}" data-lon="${escapeHtml(item.lon)}" 
                     style="display: grid; grid-template-columns: 100px 1fr 120px 100px; gap: 20px; padding: 15px; border-bottom: 1px solid rgba(255,255,255,0.03); cursor: pointer; transition: background 0.2s;">
                    <div style="color: #6b7a99; font-size: 11px;">${escapeHtml(time.split(',')[1])}</div>
                    <div style="font-weight: 600;"> ${escapeHtml(item.name)}</div>
                    <div>
                        <span class="risk-badge ${escapeHtml(riskClass)}" style="font-size: 10px; padding: 2px 8px;">
                            ${escapeHtml(item.primary_threat.toUpperCase())}
                        </span>
                    </div>
                    <div style="text-align: right; color: ${riskClass === 'high' ? '#ff5252' : '#a8b3cf'}; font-weight: bold;">
                        ${escapeHtml(item.overall_risk)}
                    </div>
                </div>
            `;
        }).join('');

    } catch (err) {
        console.error("Feed Error:", err);
        feedContainer.innerHTML = `<p style="color: #ff5252; text-align: center; padding: 20px; font-family: var(--font-body, sans-serif);"><span style="font-family: monospace; font-weight: 700; margin-right: 6px;">[OFFLINE]</span> Connection to Strategic Intelligence lost</p>`;
    }
}

async function loadMonitoredRegions() {
    const grid = document.getElementById('liveLocationsGrid');
    const statusEl = document.getElementById('regionsScanStatus');
    const scanBtn = document.getElementById('scanRegionsBtn');
    if (!grid) return;

    if (scanBtn && !scanBtn.dataset.bound) {
        scanBtn.dataset.bound = 'true';
        scanBtn.addEventListener('click', () => scanMonitoredRegions());
    }

    try {
        const [locResp, history] = await Promise.all([
            fetch(`${API_BASE_URL}/locations`),
            fetchSharedPredictionHistory().catch(() => []),
        ]);
        if (!locResp.ok) throw new Error(`Locations fetch failed (${locResp.status})`);
        const dataRes = await locResp.json();
        const locations = dataRes.locations || [];

        const latestByName = new Map();
        for (const item of history) {
            if (item && item.name && !latestByName.has(item.name)) {
                latestByName.set(item.name, item);
            }
        }

        grid.innerHTML = '';
        for (const loc of locations) {
            const snap = latestByName.get(loc.name);
            const card = createRegionCard(loc, snap);
            grid.appendChild(card);
        }
        if (statusEl) {
            statusEl.textContent = `Cached snapshots (${latestByName.size} recent) — zero auto-predict load`;
        }
    } catch (err) {
        console.error('Regions Error:', err);
        if (statusEl) statusEl.textContent = 'Unable to load monitored regions';
        grid.innerHTML = '<div style="text-align:center;padding:24px;grid-column:1/-1;color:#EF4444;">Failed to load monitored region snapshots.</div>';
    }
}

function createRegionCard(loc, snap) {
    const risk = snap ? (snap.overall_risk || 'LOW') : 'UNKNOWN';
    const threat = snap ? (snap.primary_threat || 'NONE').toUpperCase() : 'NOT SCANNED YET';
    const temp = snap && snap.weather && snap.weather.temperature != null ? `${snap.weather.temperature}°C` : '--';
    const hum = snap && snap.weather && snap.weather.humidity != null ? `${snap.weather.humidity}%` : '--';
    const pres = snap && snap.weather && snap.weather.pressure != null ? `${snap.weather.pressure} hPa` : '--';

    const card = document.createElement('div');
    card.className = 'location-card';
    card.dataset.regionName = loc.name;
    card.setAttribute('role', 'button');
    card.setAttribute('tabindex', '0');
    card.setAttribute('aria-label', `Inspect ${loc.name}`);
    card.onclick = () => viewLocation(loc.name, loc.lat, loc.lon);
    card.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            viewLocation(loc.name, loc.lat, loc.lon);
        }
    };

    card.innerHTML = `
        <div class="location-header">
            <h3>${escapeHtml(loc.name)}</h3>
            <span class="risk-badge ${escapeHtml(risk.toLowerCase())}">${escapeHtml(risk)}</span>
        </div>
        <div class="location-stats">
            <div class="location-stat"><span>Temp: ${escapeHtml(temp)}</span></div>
            <div class="location-stat"><span>RH: ${escapeHtml(hum)}</span></div>
            <div class="location-stat"><span>Pres: ${escapeHtml(pres)}</span></div>
        </div>
        <p class="location-status">Status: ${escapeHtml(threat)}</p>
    `;
    return card;
}

async function scanMonitoredRegions() {
    const grid = document.getElementById('liveLocationsGrid');
    const statusEl = document.getElementById('regionsScanStatus');
    const scanBtn = document.getElementById('scanRegionsBtn');
    if (!grid) return;

    if (scanBtn) scanBtn.disabled = true;
    if (statusEl) statusEl.textContent = 'Running parallel live scan (max 6 regions)...';

    try {
        const locResp = await fetch(`${API_BASE_URL}/locations`);
        if (!locResp.ok) throw new Error(`Locations fetch failed (${locResp.status})`);
        const locations = ((await locResp.json()).locations || []).slice(0, 6);
        let done = 0;
        let rateLimited = false;

        // Run in parallel batches of 3 to speed up live updates while staying gentle on rate limits
        const BATCH_SIZE = 3;
        for (let i = 0; i < locations.length && !rateLimited; i += BATCH_SIZE) {
            const batch = locations.slice(i, i + BATCH_SIZE);
            await Promise.all(batch.map(async (loc) => {
                try {
                    const predResp = await fetch(`${API_BASE_URL}/predict`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ lat: loc.lat, lon: loc.lon, name: loc.name }),
                    });
                    if (predResp.status === 429) {
                        rateLimited = true;
                        if (statusEl) statusEl.textContent = `Rate limit reached after ${done} region(s) — retry shortly`;
                        return;
                    }
                    if (!predResp.ok) return;
                    const pred = await predResp.json();
                    done += 1;

                    // Progressive update: refresh this region card immediately as soon as data arrives
                    const liveSnap = {
                        overall_risk: pred.overall_risk_level || 'LOW',
                        primary_threat: pred.primary_threat || 'NONE',
                        weather: pred.current_weather || {},
                    };
                    const existingCard = Array.from(grid.querySelectorAll('.location-card'))
                        .find(el => el.dataset.regionName === loc.name);
                    if (existingCard) {
                        existingCard.replaceWith(createRegionCard(loc, liveSnap));
                    }
                    if (!rateLimited && statusEl) {
                        statusEl.textContent = `Live updating... ${done}/${locations.length}`;
                    }
                } catch (locErr) {
                    console.warn(`Live scan failed for ${loc.name}:`, locErr);
                }
            }));
        }

        if (!rateLimited) {
            if (statusEl) statusEl.textContent = `Live scan complete (${done} regions updated)`;
            loadGlobalFeed(true);
        }
    } catch (err) {
        console.error('On-demand scan error:', err);
        if (statusEl) statusEl.textContent = 'Live scan failed — showing cached data';
    } finally {
        if (scanBtn) scanBtn.disabled = false;
    }
}


// Count-up animation function
function animateValue(obj, start, end, duration) {
    let startTimestamp = null;
    const step = (timestamp) => {
        if (!startTimestamp) startTimestamp = timestamp;
        const progress = Math.min((timestamp - startTimestamp) / duration, 1);
        obj.innerHTML = Math.floor(progress * (end - start) + start);
        if (progress < 1) {
            window.requestAnimationFrame(step);
        }
    };
    window.requestAnimationFrame(step);
}

async function updateKPICards() {
    const safeElem = document.getElementById('safeLocations');
    const fireElem = document.getElementById('fireAlerts');
    const floodElem = document.getElementById('floodAlerts');
    const cycloneElem = document.getElementById('cycloneAlerts');
    const heatElem = document.getElementById('heatwaveAlerts');
    const landslideElem = document.getElementById('landslideAlerts');
    const droughtElem = document.getElementById('droughtAlerts');
    const surgeElem = document.getElementById('surgeAlerts');
    const lightningElem = document.getElementById('lightningAlerts');

    try {
        const summaryResp = await fetch(`${API_BASE_URL}/analytics/summary`);
        if (!summaryResp.ok) throw new Error("Summary API unavailable");
        const summary = await summaryResp.json();

        const setMetric = (el, value) => {
            if (!el) return;
            if (value === undefined || value === null) {
                el.textContent = '--';
            } else {
                animateValue(el, 0, value, 800);
            }
        };

        const targetCount = summary.monitored_locations ?? summary.total_count ?? null;
        setMetric(safeElem, targetCount);
        setMetric(fireElem, summary.fire_alerts);
        setMetric(floodElem, summary.flood_alerts);
        setMetric(cycloneElem, summary.cyclone_alerts);
        setMetric(heatElem, summary.heatwave_alerts);
        setMetric(landslideElem, summary.landslide_alerts);
        setMetric(droughtElem, summary.drought_alerts);
        setMetric(surgeElem, summary.storm_surge_alerts);
        setMetric(lightningElem, summary.lightning_alerts);

        if (typeof notificationSystem !== 'undefined') {
            notificationSystem.success('Intelligence Hub Synchronized', 3000);
        }
    } catch (err) {
        console.error('KPI summary load failed:', err);
        [safeElem, fireElem, floodElem, cycloneElem, heatElem, landslideElem, droughtElem, surgeElem, lightningElem].forEach(el => {
            if (el) el.textContent = '--';
        });
        const subtitle = document.querySelector('.hero-dashboard .page-subtitle');
        if (subtitle) {
            subtitle.textContent = '[STATUS: OFFLINE] • [SUMMARY API UNAVAILABLE] • [PHYSICS RULE ENGINE: STANDBY]';
            subtitle.style.color = '#ef4444';
        }
    }
}


function viewDetailed(name, lat, lon) {
    window.location.href = `prediction.html?lat=${lat}&lon=${lon}&name=${encodeURIComponent(name)}`;
}

function viewLocation(name, lat, lon) {
    window.location.href = `prediction.html?lat=${lat}&lon=${lon}&name=${encodeURIComponent(name)}`;
}

// ═══════════════════════════════════════════════════════════════════
// SPRINT 3, 4, 5: COMMANDER MODULES DATA CONTROLLERS
// ═══════════════════════════════════════════════════════════════════

function generateHydrographSvg(waterLevel, dangerLevel, status) {
    const width = 110;
    const height = 34;
    const maxVal = Math.max(waterLevel, dangerLevel) * 1.05;
    const minVal = Math.min(waterLevel, dangerLevel) * 0.88;
    const range = (maxVal - minVal) || 1;

    const isDanger = status === 'DANGER';
    const isAlert = status === 'ALERT';

    const offsets = isDanger
        ? [-0.18, -0.14, -0.09, -0.04, +0.01, 0]
        : isAlert
            ? [-0.12, -0.09, -0.06, -0.03, -0.01, 0]
            : [+0.02, -0.01, +0.02, -0.01, +0.01, 0];

    const pts = offsets.map((off, idx) => {
        const val = waterLevel * (1 + off);
        const x = Math.round((idx / 5) * (width - 12) + 6);
        const y = Math.round(height - ((val - minVal) / range) * (height - 10) - 5);
        return { x, y };
    });

    const pathD = pts.reduce((acc, p, i) => i === 0 ? `M ${p.x} ${p.y}` : `${acc} L ${p.x} ${p.y}`, '');
    const areaD = `${pathD} L ${pts[pts.length - 1].x} ${height} L ${pts[0].x} ${height} Z`;
    const dangerY = Math.max(3, Math.min(height - 3, Math.round(height - ((dangerLevel - minVal) / range) * (height - 10) - 5)));
    const strokeColor = isDanger ? '#ef4444' : isAlert ? '#eab308' : '#38bdf8';
    const gradId = `hydro-${Math.round(waterLevel * 100)}`;

    return `
        <svg width="${width}" height="${height}" style="overflow: visible; display: inline-block;">
            <defs>
                <linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="${strokeColor}" stop-opacity="0.4"/>
                    <stop offset="100%" stop-color="${strokeColor}" stop-opacity="0.0"/>
                </linearGradient>
            </defs>
            <line x1="2" y1="${dangerY}" x2="${width - 2}" y2="${dangerY}" stroke="#ef4444" stroke-dasharray="3,2" stroke-width="1.2" opacity="0.85" />
            <path d="${areaD}" fill="url(#${gradId})" />
            <path d="${pathD}" fill="none" stroke="${strokeColor}" stroke-width="2" stroke-linecap="round" />
            <circle cx="${pts[pts.length - 1].x}" cy="${pts[pts.length - 1].y}" r="3.5" fill="${strokeColor}">
                <animate attributeName="r" values="3;4.5;3" dur="2s" repeatCount="indefinite"/>
            </circle>
        </svg>
    `;
}

async function loadRiverGaugesDashboard() {
    const container = document.getElementById('riverGaugesContainer');
    if (!container) return;

    try {
        const res = await fetch(`${API_BASE_URL}/gauges`);
        if (!res.ok) return;
        const data = await res.json();

        container.innerHTML = data.gauges.slice(0, 4).map(g => {
            const statusColor = g.status === 'DANGER' ? '#ef4444' : g.status === 'ALERT' ? '#eab308' : '#38bdf8';
            return `
                <div style="display: flex; justify-content: space-between; align-items: center; background: rgba(255,255,255,0.02); border: 1px solid rgba(255,255,255,0.05); padding: 8px 12px; border-radius: 8px;">
                    <div style="flex: 1; padding-right: 8px;">
                        <div style="display: flex; align-items: center; gap: 6px; margin-bottom: 3px;">
                            <span style="font-size: 12px; font-weight: 700; color: #fff;">${g.station_name.split('(')[0]}</span>
                            <span style="font-size: 9px; font-weight: 700; color: ${statusColor}; background: rgba(255,255,255,0.05); border: 1px solid ${statusColor}44; padding: 1px 5px; border-radius: 3px;">
                                ${g.status}
                            </span>
                        </div>
                        <div style="font-size: 10px; color: #94a3b8;">
                            Level: <strong style="color: #fff;">${g.water_level_m}m</strong> | Danger: <span style="color: #f87171;">${g.danger_level_m}m</span>
                            <div style="font-size: 9px; color: #38bdf8; margin-top: 2px;">${g.data_source || 'Hydrology Feed'} • ${g.flow_rate_cumecs || '--'} m³/s</div>
                        </div>
                    </div>
                    <div style="display: flex; flex-direction: column; align-items: flex-end;">
                        ${generateHydrographSvg(g.water_level_m, g.danger_level_m, g.status)}
                        <span style="font-size: 8px; color: #64748b; letter-spacing: 0.5px; margin-top: 2px;">24H HYDROGRAPH</span>
                    </div>
                </div>
            `;
        }).join('');
    } catch (e) {
        console.error('River gauges load error:', e);
    }
}

async function triggerSimulatedSurge() {
    try {
        const res = await fetch(`${API_BASE_URL}/gauges/simulate_reading`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ station_id: 1, delta_meters: 0.4 })
        });
        if (res.ok) {
            const result = await res.json();
            if (typeof notificationSystem !== 'undefined') {
                notificationSystem.warning(`Hydrological Surge Warning: ${result.station_name} water level surged to ${result.new_water_level_m}m (${result.new_status})!`, 5000);
            }
            await loadRiverGaugesDashboard();
        }
    } catch (e) {
        console.error(e);
    }
}

async function loadResourcesDashboard() {
    const container = document.getElementById('resourcesSummaryContainer');
    if (!container) return;

    try {
        const res = await fetch(`${API_BASE_URL}/resources`);
        if (!res.ok) return;
        const data = await res.json();
        const m = data.capacity_metrics;

        container.innerHTML = `
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-bottom: 8px;">
                <div style="background: rgba(255,255,255,0.02); padding: 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.05);">
                    <div style="font-size: 10px; color: #94a3b8;">TOTAL SHELTER CAPACITY</div>
                    <div style="font-size: 16px; font-weight: 700; color: #10b981;">${escapeHtml(m.total_capacity.toLocaleString())}</div>
                </div>
                <div style="background: rgba(255,255,255,0.02); padding: 8px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.05);">
                    <div style="font-size: 10px; color: #94a3b8;">CURRENT OCCUPANCY</div>
                    <div style="font-size: 16px; font-weight: 700; color: #38bdf8;">${escapeHtml(m.total_occupancy.toLocaleString())} (${escapeHtml(m.utilization_pct)}%)</div>
                </div>
            </div>
            <div style="font-size: 11px; color: #94a3b8;">
                Available Hubs: ${escapeHtml(data.resources.filter(r => r.status === 'AVAILABLE').length)} of ${escapeHtml(data.count)} units operational
            </div>
        `;
    } catch (e) {
        console.error('Resources load error:', e);
    }
}

async function runAutoAllocation() {
    const resultBox = document.getElementById('allocationResultBox');
    resultBox.style.display = 'block';
    resultBox.innerHTML = 'Computing optimal impact-based resource routing...';

    try {
        const res = await fetch(`${API_BASE_URL}/resources/allocate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                disaster_type: 'flood',
                target_latitude: 28.6650,
                target_longitude: 77.2490,
                severity: 'HIGH',
                required_shelter_capacity: 500,
                required_vehicles: 2
            })
        });

        if (res.ok) {
            const data = await res.json();
            const plan = data.allocation_plan;
            resultBox.innerHTML = `
                <strong style="color: #38bdf8; display: block; margin-bottom: 6px;">DISPATCH DIRECTIVE ISSUED</strong>
                <p style="margin: 0 0 6px 0;">${escapeHtml(data.recommendation)}</p>
                <div style="font-size: 11px; color: #94a3b8;">
                    Reserved Hubs: ${plan.shelters_dispatched.map(s => escapeHtml(s.name)).join(', ')}<br>
                    Dispatched Fleet: ${plan.vehicles_dispatched.map(v => escapeHtml(v.name)).join(', ')}
                </div>
            `;
            if (typeof notificationSystem !== 'undefined') {
                notificationSystem.success('Emergency allocation order dispatched to field units!', 4000);
            }
        }
    } catch (e) {
        resultBox.innerHTML = '<span style="color: #ef4444;">Failed to calculate resource allocation plan.</span>';
    }
}

async function loadCrowdReportsDashboard() {
    const container = document.getElementById('crowdReportsFeedContainer');
    if (!container) return;

    try {
        const res = await fetch(`${API_BASE_URL}/crowd/reports?limit=10`);
        if (!res.ok) return;
        const data = await res.json();

        if (data.reports.length === 0) {
            container.innerHTML = '<div style="color: #64748b; font-size: 12px; padding: 10px;">No pending citizen reports.</div>';
            return;
        }

        container.innerHTML = data.reports.map(r => {
            const isVerified = r.is_verified === 1;
            const isRejected = r.is_verified === -1;
            const isPending = r.is_verified === 0;

            const badgeColor = isVerified ? '#10b981' : isRejected ? '#ef4444' : '#eab308';
            const badgeText = isVerified ? 'VERIFIED [OFFICIAL]' : isRejected ? 'DISMISSED' : 'PENDING REVIEW';

            return `
                <div style="background: rgba(255,255,255,0.02); border: 1px solid rgba(255,255,255,0.05); padding: 9px 10px; border-radius: 6px; margin-bottom: 6px;">
                    <div style="display: flex; justify-content: space-between; align-items: flex-start; gap: 8px;">
                        <div>
                            <div style="font-size: 12px; font-weight: 700; color: #fff; display: flex; align-items: center; gap: 6px;">
                                <span></span> ${escapeHtml(r.location_name)}
                                <span style="font-size: 9px; font-weight: 600; color: #38bdf8; text-transform: uppercase;">[${escapeHtml(r.report_type)}]</span>
                            </div>
                            <div style="font-size: 11px; color: #cbd5e1; margin-top: 2px;">${escapeHtml(r.description)}</div>
                        </div>
                        <span style="font-size: 9px; font-weight: 700; color: ${badgeColor}; border: 1px solid ${badgeColor}44; background: ${badgeColor}15; padding: 2px 6px; border-radius: 4px; white-space: nowrap;">
                            ${badgeText}
                        </span>
                    </div>

                    ${isPending ? `
                        <div style="display: flex; gap: 6px; margin-top: 8px; padding-top: 6px; border-top: 1px solid rgba(255,255,255,0.05); justify-content: flex-end;">
                            <button data-dash-action="verify-report" data-report-id="${escapeHtml(r.id)}" data-verify-mode="verify" style="background: rgba(16,185,129,0.15); border: 1px solid #10b981; color: #10b981; padding: 3px 8px; border-radius: 4px; font-size: 10px; font-weight: 700; cursor: pointer; transition: all 0.2s;">
                                Verify Ground Truth
                            </button>
                            <button data-dash-action="verify-report" data-report-id="${escapeHtml(r.id)}" data-verify-mode="reject" style="background: rgba(239,68,68,0.15); border: 1px solid #ef4444; color: #ef4444; padding: 3px 8px; border-radius: 4px; font-size: 10px; font-weight: 700; cursor: pointer; transition: all 0.2s;">
                                Dismiss
                            </button>
                        </div>
                    ` : ''}
                </div>
            `;
        }).join('');
    } catch (e) {
        console.error('Crowd reports load error:', e);
    }
}

async function verifyCitizenReport(reportId, action) {
    try {
        const token = localStorage.getItem('orion_token');
        const headers = { 'Content-Type': 'application/json' };
        if (token) headers['Authorization'] = `Bearer ${token}`;
        const res = await fetch(`${API_BASE_URL}/crowd/verify/${reportId}`, {
            method: 'POST',
            headers,
            body: JSON.stringify({ action: action })
        });
        if (res.status === 401) {
            alert('Please log in again');
            return;
        }
        if (res.ok) {
            if (typeof notificationSystem !== 'undefined') {
                if (action === 'verify') {
                    notificationSystem.success(`Citizen report #${reportId} verified and promoted to official ground-truth map!`, 4000);
                } else {
                    notificationSystem.warning(`Citizen report #${reportId} marked as dismissed/rejected.`, 4000);
                }
            }
            await loadCrowdReportsDashboard();
        }
    } catch (e) {
        console.error('Report verification failed:', e);
    }
}

// Phase 1C: one-time event delegation for dashboard feed & crowd-report controls
document.addEventListener('click', (e) => {
    const el = e.target.closest('[data-dash-action]');
    if (!el) return;
    const action = el.dataset.dashAction;
    if (action === 'view-detailed') {
        viewDetailed(el.dataset.name, Number(el.dataset.lat), Number(el.dataset.lon));
    } else if (action === 'verify-report') {
        verifyCitizenReport(Number(el.dataset.reportId), el.dataset.verifyMode);
    }
});

// ═══════════════════════════════════════════════
// SYSTEM HEARTBEAT — TECHNOLOGY-STACK POPOVERS
// ═══════════════════════════════════════════════
let _hazardTechCache = null;
let _hazardTechLoadFailed = false;
let _activeTechTile = null;
let _techHideTimer = null;

const _TECH_TITLES = {
    fire: 'Wildfire',
    flood: 'Flood',
    cyclone: 'Cyclone',
    heatwave: 'Heatwave',
    landslide: 'Landslide',
    drought: 'Drought',
    storm_surge: 'Storm Surge',
    lightning: 'Lightning',
    monitored_cities: 'Tracked Global Cities (18 Watchpoints)',
};

async function loadHazardTechnologyMetadata() {
    if (_hazardTechCache) return _hazardTechCache;
    try {
        const res = await fetch(`${API_BASE_URL}/hazards/technology`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (data && typeof data === 'object') {
            _hazardTechCache = data;
            _hazardTechLoadFailed = false;
            return _hazardTechCache;
        }
    } catch (e) {
        console.warn('Hazard technology metadata unavailable:', e);
    }
    _hazardTechLoadFailed = true;
    return null;
}

function _ensureTechPopover() {
    let pop = document.getElementById('hazardTechPopover');
    if (pop) return pop;
    pop = document.createElement('div');
    pop.id = 'hazardTechPopover';
    pop.className = 'hazard-tech-popover';
    pop.setAttribute('role', 'tooltip');
    pop.hidden = true;
    pop.addEventListener('mouseenter', () => {
        if (_techHideTimer) {
            clearTimeout(_techHideTimer);
            _techHideTimer = null;
        }
    });
    pop.addEventListener('mouseleave', () => _scheduleHideTechPopover());
    document.body.appendChild(pop);
    return pop;
}

function _renderTechPopoverContent(pop, key) {
    const title = _TECH_TITLES[key] || key;
    const meta = _hazardTechCache && _hazardTechCache[key];

    if (!meta) {
        const msg = _hazardTechLoadFailed
            ? 'Technology metadata unavailable right now.'
            : 'Loading technology metadata...';
        pop.innerHTML = `
            <div class="htp-header">
                <h4 class="htp-title">${escapeHtml(title)}</h4>
            </div>
            <div class="htp-text">${escapeHtml(msg)}</div>
            <div class="htp-footer">Validated external signal + experimental local rule — not own satellite/aircraft.</div>
        `;
        return;
    }

    const machines = Array.isArray(meta.machines) ? meta.machines : [];
    const bullets = machines.map(m => `<li>${escapeHtml(m)}</li>`).join('');
    const prov = meta.provenance_label || 'upstream feed';
    const footerNote = key === 'monitored_cities'
        ? 'Config watchpoints & ORION orchestration — not own satellite/aircraft.'
        : 'Validated external signal + experimental local rule — not own satellite/aircraft.';
    const orionLine = [meta.orion_consumes, meta.orion_layer].filter(Boolean).join(' → ');

    pop.innerHTML = `
        <div class="htp-header">
            <h4 class="htp-title">${escapeHtml(title)}</h4>
            <span class="htp-prov">via ${escapeHtml(prov)}</span>
        </div>
        <div class="htp-section">
            <div class="htp-label">Machines &amp; sensors</div>
            <ul class="htp-list">${bullets}</ul>
        </div>
        <div class="htp-section">
            <div class="htp-label">Processing</div>
            <div class="htp-text">${escapeHtml(meta.processing || '')}</div>
        </div>
        <div class="htp-section">
            <div class="htp-label">Upstream chain</div>
            <div class="htp-chain">${escapeHtml(meta.upstream_chain || '')}</div>
        </div>
        <div class="htp-section">
            <div class="htp-label">ORION layer</div>
            <div class="htp-text">${escapeHtml(orionLine)}</div>
        </div>
        <div class="htp-footer">${escapeHtml(footerNote)}</div>
    `;
}

function _positionTechPopover(pop, tile) {
    const rect = tile.getBoundingClientRect();
    const pad = 12;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const popRect = pop.getBoundingClientRect();
    const pw = popRect.width || 360;
    const ph = popRect.height || 260;

    let left = rect.left + (rect.width / 2) - (pw / 2);
    left = Math.max(pad, Math.min(left, vw - pw - pad));

    let top = rect.bottom + 8;
    if (top + ph > vh - pad) {
        top = rect.top - ph - 8;
    }
    top = Math.max(pad, Math.min(top, vh - ph - pad));

    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
}

function _showTechPopover(tile) {
    if (!tile) return;
    if (_techHideTimer) {
        clearTimeout(_techHideTimer);
        _techHideTimer = null;
    }
    const key = tile.dataset.techKey;
    if (!key) return;
    const pop = _ensureTechPopover();
    _renderTechPopoverContent(pop, key);
    pop.hidden = false;
    _positionTechPopover(pop, tile);
    _activeTechTile = tile;
}

function _hideTechPopover() {
    const pop = document.getElementById('hazardTechPopover');
    if (pop) pop.hidden = true;
    _activeTechTile = null;
}

function _scheduleHideTechPopover() {
    if (_techHideTimer) clearTimeout(_techHideTimer);
    _techHideTimer = setTimeout(() => _hideTechPopover(), 140);
}

function initHeartbeatTechPopovers() {
    const tiles = document.querySelectorAll('.stats-grid .stat-card[data-tech-key]');
    if (!tiles.length) return;

    tiles.forEach(tile => {
        if (tile.dataset.techBound) return;
        tile.dataset.techBound = 'true';

        tile.addEventListener('mouseenter', () => _showTechPopover(tile));
        tile.addEventListener('mouseleave', () => _scheduleHideTechPopover());
        tile.addEventListener('focusin', () => _showTechPopover(tile));
        tile.addEventListener('focusout', () => _scheduleHideTechPopover());
        tile.addEventListener('click', (e) => {
            e.stopPropagation();
            if (_activeTechTile === tile && !document.getElementById('hazardTechPopover')?.hidden) {
                _hideTechPopover();
            } else {
                _showTechPopover(tile);
            }
        });
        tile.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                if (_activeTechTile === tile && !document.getElementById('hazardTechPopover')?.hidden) {
                    _hideTechPopover();
                } else {
                    _showTechPopover(tile);
                }
            }
        });
    });

    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') _hideTechPopover();
    });
    document.addEventListener('click', (e) => {
        const pop = document.getElementById('hazardTechPopover');
        if (!pop || pop.hidden) return;
        if (!pop.contains(e.target) && !e.target.closest('.stat-card[data-tech-key]')) {
            _hideTechPopover();
        }
    });
}


