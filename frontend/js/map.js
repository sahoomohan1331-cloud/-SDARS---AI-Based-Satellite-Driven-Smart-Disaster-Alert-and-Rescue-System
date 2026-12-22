// ================================================
// ORION - Enhanced Interactive Map with Popups
// 3D Globe-like visualization with weather details
// ================================================

const API_BASE_URL = window.API_BASE_URL || (window.location.port === '5500' ? `http://${window.location.hostname || '127.0.0.1'}:8000/api` : ((window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') ? 'http://127.0.0.1:8000/api' : '/api'));

let map;
let markers = {};
let currentInfoWindow = null;
let terrainLayers = {};
let currentLayerName = 'dark';
let liveDisastersLayer = L.layerGroup();
let liveDisasterMarkers = [];

// Global monitored locations (diverse worldwide coverage)
const monitoredLocations = [
    // Asia
    { name: 'Tokyo, JP', lat: 35.6762, lon: 139.6503, region: 'Asia' },
    { name: 'Mumbai, IN', lat: 19.0760, lon: 72.8777, region: 'Asia' },
    { name: 'Singapore, SG', lat: 1.3521, lon: 103.8198, region: 'Asia' },
    { name: 'Seoul, KR', lat: 37.5665, lon: 126.9780, region: 'Asia' },
    { name: 'Bangkok, TH', lat: 13.7563, lon: 100.5018, region: 'Asia' },
    // Europe
    { name: 'London, UK', lat: 51.5074, lon: -0.1278, region: 'Europe' },
    { name: 'Paris, FR', lat: 48.8566, lon: 2.3522, region: 'Europe' },
    { name: 'Berlin, DE', lat: 52.5200, lon: 13.4050, region: 'Europe' },
    { name: 'Madrid, ES', lat: 40.4168, lon: -3.7038, region: 'Europe' },
    // Americas
    { name: 'New York, US', lat: 40.7128, lon: -74.0060, region: 'Americas' },
    { name: 'Los Angeles, US', lat: 34.0522, lon: -118.2437, region: 'Americas' },
    { name: 'São Paulo, BR', lat: -23.5505, lon: -46.6333, region: 'Americas' },
    { name: 'Toronto, CA', lat: 43.6532, lon: -79.3832, region: 'Americas' },
    // Africa & Middle East
    { name: 'Cairo, EG', lat: 30.0444, lon: 31.2357, region: 'Africa' },
    { name: 'Lagos, NG', lat: 6.5244, lon: 3.3792, region: 'Africa' },
    { name: 'Dubai, AE', lat: 25.2048, lon: 55.2708, region: 'Middle East' },
    // Oceania
    { name: 'Sydney, AU', lat: -33.8688, lon: 151.2093, region: 'Oceania' }
];

// Initialize map on page load
document.addEventListener('DOMContentLoaded', () => {
    initializeMap();
    loadAllLocations();
    loadLiveDisasters();

    // Auto-refresh every 5 minutes
    setInterval(refreshMap, 300000);
});

// Initialize Leaflet map
function initializeMap() {
    // Create map with custom styling - WORLD VIEW
    map = L.map('map', {
        center: [20, 0], // World center
        zoom: 2,         // Zoomed out to show world
        zoomControl: true,
        maxBounds: [[-90, -180], [90, 180]],
        worldCopyJump: true
    });

    // Define all available terrain layers
    terrainLayers = {
        dark: L.layerGroup([
            L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}', {
                attribution: 'Tiles &copy; Esri',
                maxZoom: 16
            }),
            L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}', {
                maxZoom: 16
            })
        ]),
        satellite: L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', {
            attribution: 'Tiles &copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EBP, and the GIS User Community'
        }),
        terrain: L.tileLayer('https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png', {
            maxZoom: 17,
            attribution: 'Map data: &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors, <a href="http://viewfinderpanoramas.org">SRTM</a> | Map style: &copy; <a href="https://opentopomap.org">OpenTopoMap</a> (<a href="https://creativecommons.org/licenses/by-sa/3.0/">CC-BY-SA</a>)'
        }),
        streets: L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
            attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        })
    };

    // Add initial dark tactical layer
    terrainLayers.dark.addTo(map);
    liveDisastersLayer.addTo(map);

    // Add scale
    L.control.scale({
        position: 'bottomleft',
        imperial: false
    }).addTo(map);

    // Click anywhere on map to get weather data
    map.on('click', async function (e) {
        const lat = e.latlng.lat;
        const lon = e.latlng.lng;
        if (typeof notificationSystem !== 'undefined') {
            notificationSystem.info('Fetching weather data...', 2000);
        }
        await showWeatherForLocation(lat, lon, e.latlng);
    });
}

// ⭐ Tactical Radar Scan Sweep Animation on Map
function triggerMapRadarSweep() {
    let sweep = document.getElementById('mapRadarSweep') || document.querySelector('.map-radar-sweep');
    if (!sweep) {
        const wrapper = document.querySelector('.map-wrapper') || document.getElementById('map')?.parentElement;
        if (wrapper) {
            sweep = document.createElement('div');
            sweep.className = 'map-radar-sweep';
            sweep.id = 'mapRadarSweep';
            wrapper.appendChild(sweep);
        }
    }
    if (sweep) {
        sweep.classList.remove('active');
        void sweep.offsetWidth; // Force reflow
        sweep.classList.add('active');
        setTimeout(() => sweep.classList.remove('active'), 850);
    }
}

// ⭐ Collapsible Terrain Menu Handlers
function toggleTerrainMenu(e) {
    if (e) e.stopPropagation();
    const selector = document.getElementById('terrainSelector');
    if (selector) selector.classList.toggle('expanded');
}

function selectTerrain(type, e) {
    if (e) e.stopPropagation();
    setTerrain(type);
    setTimeout(() => {
        const selector = document.getElementById('terrainSelector');
        if (selector) selector.classList.remove('expanded');
    }, 350);
}

// Global outside-click listener for closing menu
document.addEventListener('click', (e) => {
    const selector = document.getElementById('terrainSelector');
    if (selector && !selector.contains(e.target)) {
        selector.classList.remove('expanded');
    }
});

// ⭐ Switch Terrain Function
function setTerrain(type) {
    if (!terrainLayers[type]) return;

    // Remove current layer
    map.removeLayer(terrainLayers[currentLayerName]);

    // Add new layer
    terrainLayers[type].addTo(map);
    currentLayerName = type;

    // Trigger tactical radar scan sweep
    triggerMapRadarSweep();

    // Update UI buttons
    document.querySelectorAll('.terrain-btn').forEach(btn => btn.classList.remove('active'));
    const activeBtn = document.querySelector(`.terrain-btn[onclick*="'${type}'"]`) || document.querySelector(`.terrain-btn[onclick*="${type}"]`);
    if (activeBtn) activeBtn.classList.add('active');

    if (typeof notificationSystem !== 'undefined') {
        notificationSystem.info(`Switched to ${type.toUpperCase()} mode`, 2000);
    }
}

// Load all monitored and historical locations (never fire a 17-city /predict storm on load)
async function loadAllLocations() {
    console.log("Map: Loading monitored nodes and historical intelligence from DB...");

    let history = [];
    try {
        const response = await fetch(`${API_BASE_URL}/predictions/history?limit=100`);
        if (response.ok) {
            history = await response.json();
        }
    } catch (err) {
        console.error("Failed to load historical sensor data:", err);
    }

    const latestByName = new Map();
    for (const record of history) {
        if (record && record.name && !latestByName.has(record.name)) {
            latestByName.set(record.name, record);
        }
    }

    const toPseudoPrediction = (record) => ({
        overall_risk_level: record.overall_risk,
        primary_threat: record.primary_threat,
        timestamp: record.timestamp,
        fire: { confidence: record.risk_scores?.fire ?? 0, risk_level: record.overall_risk, reasons: ["Archived Prediction Record"] },
        flood: { confidence: record.risk_scores?.flood ?? 0, risk_level: record.overall_risk, reasons: [] },
        cyclone: { confidence: record.risk_scores?.cyclone ?? 0, risk_level: record.overall_risk, reasons: [] },
        current_weather: record.weather || {}
    });

    // 1. Render monitored locations using cached DB history, or on-click live scan marker
    for (const location of monitoredLocations) {
        const cached = latestByName.get(location.name);
        if (cached) {
            addLocationMarker(location, toPseudoPrediction(cached));
        } else {
            addFallbackMarker(location);
        }
    }

    // 2. Render additional historical predictions from the database
    history.forEach(record => {
        if (monitoredLocations.some(m => m.name === record.name)) return;
        if (!record.name || record.name.includes('Route Waypoint') || record.name.includes('Sector')) {
            return;
        }
        if (record.lat == null || record.lon == null) return;

        const historyLoc = {
            name: record.name,
            lat: record.lat,
            lon: record.lon,
            isHistory: true
        };
        addLocationMarker(historyLoc, toPseudoPrediction(record));
    });
}

// ⭐ ENHANCED: Faster popups with parallel data fetching, closeButton, and progressive fallback
async function showWeatherForLocation(lat, lon, latlng) {
    let loadingPopup = null;
    let tempMarker = null;
    try {
        // 1. Create loading popup immediately with close button enabled
        loadingPopup = L.popup({
            className: 'custom-popup tact-popup',
            maxWidth: 400,
            closeButton: true
        })
            .setLatLng(latlng)
            .setContent(`
                <div class="popup-loading-state">
                    <div class="tactical-loader">
                        <div class="loader-ring"></div>
                        <div class="loader-core"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#00f2ff" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg></div>
                    </div>
                    <div class="loading-info">
                        <h3>INITIALIZING SENSOR FUSION</h3>
                        <p class="scanning-text">Target: ${lat.toFixed(4)}, ${lon.toFixed(4)}</p>
                        <div class="scan-bar"><div class="scan-progress"></div></div>
                    </div>
                </div>
            `)
            .openOn(map);

        // 2. Parallel data fetching with resilient fallback
        const locationPromise = getLocationName(lat, lon);
        let prediction = null;
        try {
            prediction = await fetchPrediction(lat, lon, `Sector [${lat.toFixed(2)}, ${lon.toFixed(2)}]`);
        } catch (predErr) {
            console.warn("Prediction fetch error, using tactical estimation:", predErr);
        }

        // Honest unavailable state if predictive API times out or errors (never fabricate data)
        if (!prediction) {
            const displayName = `${lat.toFixed(4)}°, ${lon.toFixed(4)}°`;
            loadingPopup.setContent(`
                <div class="location-popup clicked-location">
                    <div class="popup-header">
                        <div class="target-title">
                            <span style="display:flex; align-items:center;"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#94a3b8" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg></span>
                            <h3>${escapeHtml(displayName)}</h3>
                        </div>
                        <div class="overall-badge" style="background: #475569; color: #f8fafc; font-weight: 700; padding: 3px 8px; border-radius: 4px; font-size: 11px;">
                            UNAVAILABLE
                        </div>
                    </div>
                    <div class="popup-telem" style="display: flex; justify-content: space-between; font-size: 11px; color: #94a3b8; margin-bottom: 8px;">
                        <span>COORDS: ${lat.toFixed(4)}, ${lon.toFixed(4)}</span>
                        <span style="color: #94a3b8; font-weight: 600;">No live data returned</span>
                    </div>
                    <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 10px; margin-bottom: 10px; font-size: 11px; color: #cbd5e1; line-height: 1.5;">
                        Live prediction request timed out or failed. No placeholder weather or risk numbers are shown.
                    </div>
                    <button data-map-action="retry-predict" data-lat="${lat}" data-lon="${lon}"
                            class="btn-popup-detail btn-popup-primary" style="width: 100%; margin-bottom: 5px; padding: 8px; font-size: 12px;">
                        RETRY LIVE PREDICTION
                    </button>
                </div>
            `);
            locationPromise.then(realName => {
                if (realName) {
                    const el = document.querySelector('.leaflet-popup-content .target-title h3');
                    if (el) el.innerText = realName;
                }
            });
            return;
        }

        // 3. Render content immediately with coordinates as fallback name
        let displayName = `${lat.toFixed(4)}°, ${lon.toFixed(4)}°`;
        const popupContent = createClickPopupContent({
            name: displayName,
            lat: lat,
            lon: lon
        }, prediction);

        loadingPopup.setContent(popupContent);

        // 4. Update name asynchronously (Fixed selector bug)
        locationPromise.then(realName => {
            if (realName) {
                const titleTargets = [
                    '.target-title h3',
                    '.popup-header h3',
                    '.location-popup .popup-header h3'
                ];

                let updated = false;
                titleTargets.forEach(selector => {
                    const el = document.querySelector(`.leaflet-popup-content ${selector}`);
                    if (el && !updated) {
                        el.innerText = realName;
                        el.style.color = '#00f2ff';
                        updated = true;
                    }
                });

                if (typeof notificationSystem !== 'undefined') {
                    notificationSystem.success(`Target identified: ${realName}`, 2000);
                }
            }
        });

        // 5. Temporary tactical marker
        const maxRisk = getMaxRisk(prediction);
        tempMarker = L.circleMarker(latlng, {
            radius: 12,
            fillColor: getRiskColor(maxRisk),
            color: '#fff',
            weight: 3,
            opacity: 1,
            fillOpacity: 0.8,
            className: 'pulse-marker'
        }).addTo(map);

        loadingPopup.on('remove', () => {
            if (tempMarker) map.removeLayer(tempMarker);
        });

    } catch (error) {
        console.error('CRITICAL MAP ERROR:', error);
        if (loadingPopup) {
            loadingPopup.setContent(`
                <div class="popup-error" style="padding: 16px; text-align: center;">
                    <h4 style="color: #fff; margin-bottom: 6px;">TELEMETRY TIMEOUT</h4>
                    <p style="color: #94a3b8; font-size: 12px; margin-bottom: 12px;">Unable to synchronize with predictive engine.</p>
                    <button onclick="map.closePopup()" style="background: rgba(255,255,255,0.1); border: 1px solid rgba(255,255,255,0.2); color: #fff; padding: 6px 14px; border-radius: 6px; cursor: pointer;">Dismiss</button>
                </div>
            `);
        }
        notificationSystem?.error('Map Signal Lost');
    }
}

// Get location name from coordinates with timeout
async function getLocationName(lat, lon) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    try {
        const response = await fetch(
            `https://nominatim.openstreetmap.org/reverse?format=json&lat=${lat}&lon=${lon}&zoom=14`,
            {
                headers: { 'Accept-Language': 'en', 'User-Agent': 'ORION-System/1.0' },
                signal: controller.signal
            }
        );
        clearTimeout(timer);

        if (response.ok) {
            const data = await response.json();
            const addr = data.address;

            if (!addr) return data.display_name || `${lat.toFixed(3)}°, ${lon.toFixed(3)}°`;

            // Build premium area name
            const parts = [];
            if (addr.suburb) parts.push(addr.suburb);
            else if (addr.neighbourhood) parts.push(addr.neighbourhood);

            const city = addr.city || addr.town || addr.village;
            if (city) parts.push(city);

            const state = addr.state;
            if (state && parts.length < 2) parts.push(state);

            if (parts.length === 0) return addr.country || `${lat.toFixed(3)}°, ${lon.toFixed(3)}°`;
            return parts.join(', ');
        }
    } catch (error) {
        clearTimeout(timer);
        console.warn('Geocoding timeout or blocked:', error);
    }
    return `${lat.toFixed(3)}°, ${lon.toFixed(3)}°`;
}

// ⭐ PREMIUM: High-Impact Tactical Popup Content (Impact-Based: Hazard x Exposure x Vulnerability)
function createClickPopupContent(location, prediction) {
    const weather = prediction.current_weather || {};
    const riskLevel = (prediction.overall_risk_level || 'Safe').toUpperCase();
    const riskClass = (prediction.overall_risk_level || 'safe').toLowerCase();

    // Support all 8 hazard types
    const allHazards = [
        { name: 'FIRE', val: prediction.fire?.confidence || 0, color: '#f97316' },
        { name: 'FLOOD', val: prediction.flood?.confidence || 0, color: '#38bdf8' },
        { name: 'CYCLONE', val: prediction.cyclone?.confidence || 0, color: '#00e5ff' },
        { name: 'HEATWAVE', val: prediction.heatwave?.confidence || 0, color: '#ef4444' },
        { name: 'DROUGHT', val: prediction.drought?.confidence || 0, color: '#eab308' },
        { name: 'LANDSLIDE', val: prediction.landslide?.confidence || 0, color: '#854d0e' },
        { name: 'STORM SURGE', val: prediction.storm_surge?.confidence || 0, color: '#06b6d4' },
        { name: 'LIGHTNING', val: prediction.lightning?.confidence || 0, color: '#eab308' }
    ].filter(h => h.val > 0.05).sort((a, b) => b.val - a.val);

    const displayHazards = allHazards.length > 0 ? allHazards.slice(0, 4) : [
        { name: 'BASELINE STABLE', val: 0.05, color: '#10b981' }
    ];

    // Exposure & Vulnerability (never substitute fabricated defaults)
    const exp = prediction.exposure || {};
    const vuln = prediction.vulnerability || {};
    const popDensity = exp.population_density > 0
        ? exp.population_density.toLocaleString() + ' /km²'
        : (exp.population_density === 0 ? 'Remote / Unpopulated' : 'N/A');
    const vulnScore = vuln.vulnerability_index != null ? Math.round(vuln.vulnerability_index * 100) + '%' : 'N/A';

    return `
        <div class="location-popup clicked-location">
            <div class="popup-header">
                <div class="target-title">
                    <span style="display:flex; align-items:center;"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#00f2ff" stroke-width="2"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="3"/></svg></span>
                    <h3>${location.name}</h3>
                </div>
                <div class="overall-badge ${riskClass}" style="background: ${getRiskColor(riskClass)}; color: #fff; font-weight: 700; padding: 3px 8px; border-radius: 4px; font-size: 11px;">
                    ${riskLevel}
                </div>
            </div>
            
            <div class="popup-telem" style="display: flex; justify-content: space-between; font-size: 11px; color: #94a3b8; margin-bottom: 8px;">
                <span>COORDS: ${location.lat.toFixed(4)}, ${location.lon.toFixed(4)}</span>
                <span style="color: #00e5ff; font-weight: 700;">Risk Assessment (Physics-based prototype)</span>
            </div>

            <!-- Impact Matrix: Exposure & Vulnerability -->
            <div style="background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 8px 10px; margin-bottom: 10px; font-size: 11px;">
                <div style="display: flex; justify-content: space-between; margin-bottom: 4px;">
                    <span style="color: #94a3b8;">Population Exposure:</span>
                    <strong style="color: #38bdf8;">${popDensity}</strong>
                </div>
                <div style="display: flex; justify-content: space-between; margin-bottom: 4px;">
                    <span style="color: #94a3b8;">Fragility Index:</span>
                    <strong style="color: #fbbf24;">${vulnScore}</strong>
                </div>
                <div style="display: flex; justify-content: space-between; border-top: 1px dashed rgba(255,255,255,0.1); padding-top: 4px; margin-top: 4px;">
                    <span style="color: #94a3b8;">Model Formulation:</span>
                    <span style="color: #e2e8f0; font-family: monospace; font-size: 10px;">Hazard × Exposure × Vulnerability</span>
                </div>
            </div>

            <div class="popup-grid" style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; margin-bottom: 8px;">
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">TEMP</span>
                    <span class="item-val" style="font-size: 11px; color: #f8fafc; font-weight: 700;">${weather.temperature != null ? weather.temperature : '--'}°C</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">RAIN</span>
                    <span class="item-val" style="font-size: 11px; color: #38bdf8; font-weight: 700;">${weather.precipitation != null ? weather.precipitation : (weather.rainfall != null ? weather.rainfall : '0.0')}mm</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">PRESSURE</span>
                    <span class="item-val" style="font-size: 11px; color: #a78bfa; font-weight: 700;">${weather.pressure != null ? weather.pressure + 'hPa' : '--'}</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">WIND</span>
                    <span class="item-val" style="font-size: 11px; color: #00e5ff; font-weight: 700;">${weather.wind_speed != null ? weather.wind_speed : '--'}k/h</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">GUSTS</span>
                    <span class="item-val" style="font-size: 11px; color: #fbbf24;">${weather.wind_gusts != null ? Math.round(weather.wind_gusts) : '--'}k/h</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">SOIL H₂O</span>
                    <span class="item-val" style="font-size: 11px; color: #34d399;">${weather.soil_moisture != null ? weather.soil_moisture.toFixed(2) : '--'}</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">HUMIDITY</span>
                    <span class="item-val" style="font-size: 11px; color: #38bdf8;">${weather.humidity != null ? weather.humidity : '--'}%</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px;">
                    <span class="item-label" style="font-size: 8px;">DEW PT</span>
                    <span class="item-val" style="font-size: 11px; color: #94a3b8;">${weather.dew_point != null ? weather.dew_point.toFixed(1) + '°' : '--'}</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px; grid-column: span 2;">
                    <span class="item-label" style="font-size: 8px;">SLOPE (${weather.terrain_source || 'DEM'})</span>
                    <span class="item-val" style="font-size: 11px; color: #10b981;">${weather.slope_available && weather.slope_deg != null ? weather.slope_deg.toFixed(1) + '°' : 'N/A'}</span>
                </div>
                <div class="grid-item" style="padding: 4px 6px; grid-column: span 2;">
                    <span class="item-label" style="font-size: 8px;">ELEVATION</span>
                    <span class="item-val" style="font-size: 11px; color: #e2e8f0;">${weather.elevation != null ? Math.round(weather.elevation) + ' m' : '--'}</span>
                </div>
            </div>

            <div class="risk-sector" style="margin-top: 10px;">
                <h4 style="font-size: 11px; color: #a8b3cf; margin-bottom: 6px; letter-spacing: 0.5px;">MULTI-HAZARD VECTOR MATRIX</h4>
                ${displayHazards.map(r => `
                    <div class="risk-row" style="margin-bottom: 5px;">
                        <div class="row-header" style="display: flex; justify-content: space-between; font-size: 11px; margin-bottom: 2px;">
                            <span style="font-weight: 600;">${r.name}</span>
                            <span style="font-weight: 700; color: ${r.color};">${Math.round(r.val * 100)}%</span>
                        </div>
                        <div class="row-bar-bg" style="height: 4px; background: rgba(255,255,255,0.1); border-radius: 2px; overflow: hidden;">
                            <div class="row-bar-fill" style="width: ${Math.min(100, Math.round(r.val * 100))}%; background: ${r.color}; height: 100%;"></div>
                        </div>
                    </div>
                `).join('')}
            </div>

            <div class="physics-logic-compact" style="margin-top: 8px; font-size: 11px; color: #94a3b8; background: rgba(15, 23, 42, 0.7); border: 1px solid rgba(0, 229, 255, 0.2); padding: 8px; border-radius: 6px;">
                <div style="margin-bottom: 2px;">> THREAT CLASSIFICATION: <strong style="color: #00e5ff;">${(prediction.primary_threat || 'STABLE').toUpperCase()}</strong> (${prediction.overall_risk_level || 'LOW'})</div>
                <div>> PHYSICS RULE: <span style="color: #f8fafc;">${(prediction[prediction.primary_threat] && prediction[prediction.primary_threat].reasons && prediction[prediction.primary_threat].reasons[0]) || (prediction.reasons && prediction.reasons[0]) || 'No rule explanation returned.'}</span></div>
            </div>

            <button data-map-action="view-detailed" data-name="${escapeHtml(location.name)}" data-lat="${escapeHtml(location.lat)}" data-lon="${escapeHtml(location.lon)}"
                    class="btn-popup-detail btn-popup-primary" style="width: 100%; margin-top: 10px; margin-bottom: 5px; padding: 8px; font-size: 12px;">
                VIEW FULL STRATEGIC INTELLIGENCE
            </button>
        </div>
    `;
}

// Add marker with custom popup
async function addLocationMarker(location, existingPrediction = null) {
    try {
        let prediction = existingPrediction;
        if (!prediction) {
            prediction = await fetchPrediction(location.lat, location.lon, location.name);
        }

        if (!prediction) {
            addFallbackMarker(location);
            return;
        }

        const maxRisk = getMaxRisk(prediction);
        const markerColor = getRiskColor(maxRisk);

        // Create custom icon
        const icon = L.divIcon({
            className: 'custom-marker',
            html: `
                <div class="marker-pin ${maxRisk} ${location.isHistory ? 'history-pin' : ''}" style="background: ${markerColor}; ${location.isHistory ? 'transform: scale(0.7); opacity: 0.8;' : ''}">
                    <div class="marker-icon">${getDisasterIcon(prediction)}</div>
                </div>
                <div class="marker-label">${location.name} ${location.isHistory ? '<br><small style="font-size: 8px;">(Archived)</small>' : ''}</div>
            `,
            iconSize: [40, 50],
            iconAnchor: [20, 50],
            popupAnchor: [0, -50]
        });

        const marker = L.marker([location.lat, location.lon], { icon }).addTo(map);
        marker.isHistory = location.isHistory || false;
        marker.riskLevel = maxRisk;

        const popupContent = createPopupContent(location, prediction);
        marker.bindPopup(popupContent, {
            maxWidth: 400,
            className: 'custom-popup tact-popup'
        });

        marker.on('click', () => {
            showLocationDetails(location, prediction);
        });

        markers[location.name] = marker;
        updateMapStatistics();

    } catch (error) {
        console.error(`Error loading ${location.name}:`, error);
        addFallbackMarker(location);
    }
}

// Unified popup content for strategic nodes
function createPopupContent(location, prediction) {
    return createClickPopupContent(location, prediction);
}

// Get maximum risk level (4-Tier: CRITICAL, HIGH, MODERATE, LOW)
function getMaxRisk(prediction) {
    if (prediction.overall_risk_level) {
        const lvl = prediction.overall_risk_level.toLowerCase();
        if (['critical', 'high', 'moderate', 'medium', 'low', 'safe'].includes(lvl)) {
            return lvl === 'medium' ? 'moderate' : lvl;
        }
    }

    const confidences = [
        prediction.fire?.confidence || 0,
        prediction.flood?.confidence || 0,
        prediction.cyclone?.confidence || 0,
        prediction.heatwave?.confidence || 0,
        prediction.drought?.confidence || 0,
        prediction.landslide?.confidence || 0,
        prediction.storm_surge?.confidence || 0,
        prediction.lightning?.confidence || 0
    ];

    const maxVal = Math.max(...confidences);
    if (maxVal > 0.85) return 'critical';
    if (maxVal > 0.60) return 'high';
    if (maxVal > 0.30) return 'moderate';
    if (maxVal > 0.10) return 'low';
    return 'safe';
}

// Get risk color (4-tier standard)
function getRiskColor(risk) {
    switch (risk?.toLowerCase()) {
        case 'critical': return '#ef4444';
        case 'high': return '#f97316';
        case 'moderate':
        case 'medium': return '#eab308';
        case 'low': return '#10b981';
        case 'safe': return '#06b6d4';
        default: return '#94a3b8';
    }
}

// Get disaster icon for all hazard types
function getDisasterIcon(prediction) {
    const threat = (prediction.primary_threat || '').toLowerCase();
    if (threat === 'fire') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>';
    }
    if (threat === 'flood' || threat === 'storm_surge') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><path d="M2 12c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/></svg>';
    }
    if (threat === 'cyclone') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><path d="M17.7 7.7a2.5 2.5 0 1 1 1.8 4.3H2"/><path d="M9.6 4.6A2 2 0 1 1 11 8H2"/></svg>';
    }
    if (threat === 'heatwave' || threat === 'drought') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/></svg>';
    }
    if (threat === 'landslide') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><path d="m8 3 4 8 5-5 5 15H2L8 3z"/></svg>';
    }
    if (threat === 'lightning') {
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>';
    }
    return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49m-8.48-.01a6 6 0 0 1 0-8.49"/></svg>';
}

// Fallback marker (when API fails)
function addFallbackMarker(location) {
    if (location.lat == null || location.lon == null) {
        console.warn(`Cannot add fallback marker for ${location.name}: coordinates missing`);
        return;
    }

    const icon = L.divIcon({
        className: 'custom-marker',
        html: `
            <div class="marker-pin low">
                <div class="marker-icon"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2"><circle cx="12" cy="12" r="2"/><path d="M16.24 7.76a6 6 0 0 1 0 8.49m-8.48-.01a6 6 0 0 1 0-8.49"/></svg></div>
            </div>
            <div class="marker-label">${location.name}</div>
        `,
        iconSize: [40, 50],
        iconAnchor: [20, 50]
    });

    const marker = L.marker([location.lat, location.lon], { icon }).addTo(map);
    marker.on('click', (e) => {
        showWeatherForLocation(location.lat, location.lon, e.latlng);
    });
    markers[location.name] = marker;
}

// Show location details in side panel
function showLocationDetails(location, prediction) {
    const infoPanel = document.getElementById('locationInfo');
    const title = document.getElementById('infoTitle');
    const content = document.getElementById('infoContent');

    title.textContent = `${location.name} - Detailed View`;

    content.innerHTML = `
        <div class="detail-section">
            <h4>Primary Threat</h4>
            <div class="threat-badge ${escapeHtml(prediction.overall_risk_level.toLowerCase())}">
                ${getDisasterIcon(prediction)} ${escapeHtml(prediction.primary_threat.toUpperCase())}
                <span class="threat-level">${escapeHtml(prediction.overall_risk_level)}</span>
            </div>
        </div>

        <div class="detail-section">
            <h4>Current Conditions</h4>
            <div class="conditions-grid">
                ${Object.entries(prediction.current_weather || {}).map(([key, value]) => `
                    <div class="condition-item">
                        <span class="key">${escapeHtml(key.replace('_', ' '))}:</span>
                        <span class="value">${escapeHtml(value)}</span>
                    </div>
                `).join('')}
            </div>
        </div>

        <div class="detail-section">
            <h4>Risk Breakdown</h4>
            ${createRiskBreakdown(prediction)}
        </div>
    `;

    infoPanel.classList.remove('hidden');
    currentInfoWindow = location.name;
}

// Create risk breakdown
function createRiskBreakdown(prediction) {
    const risks = ['fire', 'flood', 'cyclone'];
    return risks.map(risk => {
        const data = prediction[risk] || {};
        return `
            <div class="risk-detail">
                <div class="risk-detail-header">
                    <span class="risk-name">${getDisasterIcon({ primary_threat: risk })} ${risk.toUpperCase()}</span>
                    <span class="risk-confidence">${Math.round((data.confidence || 0) * 100)}%</span>
                </div>
                <div class="risk-reasons">
                    ${(data.reasons || []).map(reason => `<li>${escapeHtml(reason)}</li>`).join('')}
                </div>
            </div>
        `;
    }).join('');
}

// Close location info panel
function closeLocationInfo() {
    document.getElementById('locationInfo').classList.add('hidden');
    currentInfoWindow = null;
}

// Toggle layer visibility
function toggleLayer(layer) {
    const checkbox = document.getElementById(`show${layer.charAt(0).toUpperCase() + layer.slice(1)}`);
    // Filter markers based on layer
    // Implementation depends on how you want to filter
    console.log(`Toggle ${layer}: ${checkbox.checked}`);
}

// Refresh map data
async function refreshMap() {
    showSuccess('Refreshing map data...');

    // Clear existing markers
    Object.values(markers).forEach(marker => map.removeLayer(marker));
    markers = {};

    // Reload locations
    await loadAllLocations();
    await loadLiveDisasters();

    showSuccess('Map data refreshed!');
}

// View detailed analysis in the Dashboard/Prediction page
function viewDetailedAnalysis(name, lat, lon) {
    const targetName = name || 'Coordinate Scan';
    window.location.href = `prediction.html?lat=${lat}&lon=${lon}&name=${encodeURIComponent(targetName)}`;
}

// Add CSS for custom markers and popups
const mapStyles = document.createElement('style');
mapStyles.textContent = `
    .custom-marker {
        position: relative;
    }

    .marker-pin {
        width: 30px;
        height: 30px;
        border-radius: 50% 50% 50% 0;
        background: #4caf50;
        position: absolute;
        transform: rotate(-45deg);
        left: 50%;
        top: 50%;
        margin: -20px 0 0 -15px;
        box-shadow: 0 4px 12px rgba(0,0,0,0.4);
    }

    .marker-pin.critical { background: linear-gradient(135deg, #ef4444, #991b1b); box-shadow: 0 0 16px rgba(239,68,68,0.9); animation: pulseCritical 1.5s infinite; }
    .marker-pin.high { background: linear-gradient(135deg, #f97316, #c2410c); }
    .marker-pin.moderate { background: linear-gradient(135deg, #eab308, #a16207); }
    .marker-pin.medium { background: linear-gradient(135deg, #eab308, #a16207); }
    .marker-pin.low { background: linear-gradient(135deg, #10b981, #047857); }
    .marker-pin.safe { background: linear-gradient(135deg, #06b6d4, #0369a1); }
    .marker-pin.gauge-pin { background: linear-gradient(135deg, #38bdf8, #0284c7); border: 2px solid #fff; }
    .marker-pin.crowd-pin { background: linear-gradient(135deg, #f43f5e, #be123c); border: 2px solid #fff; }
    .marker-pin.resource-pin { background: linear-gradient(135deg, #a78bfa, #7c3aed); border: 2px solid #fff; }
    .marker-pin.road-pin { background: linear-gradient(135deg, #fbbf24, #d97706); border: 2px solid #fff; }

    @keyframes pulseCritical {
        0% { transform: rotate(-45deg) scale(1); }
        50% { transform: rotate(-45deg) scale(1.15); box-shadow: 0 0 25px rgba(239,68,68,1); }
        100% { transform: rotate(-45deg) scale(1); }
    }

    .marker-pin::after {
        content: '';
        width: 10px;
        height: 10px;
        margin: 10px 0 0 10px;
        background: #fff;
        position: absolute;
        border-radius: 50%;
    }

    .marker-icon {
        position: absolute;
        top: 50%;
        left: 50%;
        transform: translate(-50%, -50%) rotate(45deg);
        font-size: 16px;
        filter: drop-shadow(0 0 2px rgba(0,0,0,0.5));
    }

    .marker-label {
        position: absolute;
        top: 35px;
        left: 50%;
        transform: translateX(-50%);
        background: rgba(0, 0, 0, 0.8);
        color: white;
        padding: 2px 8px;
        border-radius: 4px;
        font-size: 11px;
        font-weight: 600;
        white-space: nowrap;
        pointer-events: none;
    }

    @keyframes bounce {
        0%, 100% { transform: rotate(-45deg) translateY(0); }
        50% { transform: rotate(-45deg) translateY(-10px); }
    }

    .custom-popup .leaflet-popup-content-wrapper {
        background: rgba(19, 24, 37, 0.95);
        backdrop-filter: blur(20px);
        border: 1px solid rgba(255, 255, 255, 0.1);
        border-radius: 16px;
        padding: 0;
        box-shadow: 0 8px 32px rgba(0, 0, 0, 0.5);
    }

    .custom-popup .leaflet-popup-content {
        margin: 0;
        min-width: 300px;
    }

    .location-popup {
        padding: 16px;
        color: #fff;
    }

    .popup-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        margin-bottom: 16px;
        padding-bottom: 12px;
        border-bottom: 1px solid rgba(255, 255, 255, 0.1);
    }

    .popup-header h3 {
        margin: 0;
        font-size: 18px;
        font-weight: 700;
    }

    .popup-weather h4,
    .popup-risks h4 {
        font-size: 14px;
        margin: 12px 0 8px 0;
        color: #a8b3cf;
    }

    .weather-grid-popup {
        display: grid;
        grid-template-columns: repeat(2, 1fr);
        gap: 8px;
        margin-bottom: 12px;
    }

    .weather-item-popup {
        background: rgba(255, 255, 255, 0.05);
        padding: 8px;
        border-radius: 8px;
        display: flex;
        align-items: center;
        gap: 8px;
    }

    .weather-item-popup .icon {
        font-size: 20px;
    }

    .weather-item-popup .value {
        font-size: 14px;
        font-weight: 600;
        color: #ffffff; /* Ensure visible white text */
    }

    .risk-bars {
        display: flex;
        flex-direction: column;
        gap: 8px;
    }

    .risk-bar-item {
        font-size: 13px;
    }

    .risk-bar-header {
        display: flex;
        justify-content: space-between;
        margin-bottom: 4px;
    }

    .risk-bar-track {
        height: 6px;
        background: rgba(255, 255, 255, 0.1);
        border-radius: 3px;
        overflow: hidden;
    }

    .risk-bar-fill {
        height: 100%;
        transition: width 1s ease;
    }

    .risk-bar-fill.fire { background: linear-gradient(90deg, #ff5722, #ff8a50); }
    .risk-bar-fill.flood { background: linear-gradient(90deg, #2196f3, #64b5f6); }
    .risk-bar-fill.cyclone { background: linear-gradient(90deg, #9c27b0, #ba68c8); }

    /* Simplified Popup Styles */
    .weather-brief {
        display: flex;
        justify-content: space-around;
        padding: 10px;
        background: rgba(255, 255, 255, 0.05);
        border-radius: 8px;
        margin-bottom: 15px;
        font-size: 14px;
    }

    .badge {
        font-size: 10px;
        padding: 2px 8px;
        border-radius: 10px;
        text-transform: uppercase;
        font-weight: 700;
    }
    .badge.high { background: #ff5722; color: white; }
    .badge.medium { background: #ffc107; color: black; }
    .badge.low { background: #4caf50; color: white; }

    .popup-actions {
        margin-top: 16px;
    }

    .btn-popup-detail {
        width: 100%;
        padding: 10px;
        background: #00f2ff;
        color: white;
        border: none;
        border-radius: 8px;
        font-weight: 600;
        cursor: pointer;
        transition: all 0.3s ease;
    }

    .btn-popup-detail:hover {
        transform: translateY(-2px);
        box-shadow: 0 4px 12px rgba(102, 126, 234, 0.4);
    }

    .popup-footer {
        margin-top: 12px;
        padding-top: 12px;
        border-top: 1px solid rgba(255, 255, 255, 0.1);
        text-align: center;
    }

    .popup-footer small {
        color: #6b7a99;
        font-size: 11px;
    }
`;

// ═══════════════════════════════════════════════════════════════════
// SPRINT 3, 4, 5: TELEMETRY LAYERS (GAUGES, CROWD, RESOURCES, ROADS)
// ═══════════════════════════════════════════════════════════════════

let gaugeMarkers = [];
let crowdMarkers = [];
let resourceMarkers = [];
let roadMarkers = [];

// Load River Telemetry
async function loadRiverGauges() {
    try {
        const res = await fetch(`${API_BASE_URL}/gauges`);
        if (!res.ok) return;
        const data = await res.json();

        gaugeMarkers.forEach(m => map.removeLayer(m));
        gaugeMarkers = [];

        data.gauges.forEach(g => {
            const statusColor = g.status === 'DANGER' ? '#ef4444' : g.status === 'ALERT' ? '#eab308' : '#38bdf8';
            const icon = L.divIcon({
                className: 'custom-marker',
                html: `
                    <div class="marker-pin gauge-pin" style="background: ${statusColor};">
                        <div class="marker-icon"></div>
                    </div>
                    <div class="marker-label" style="border-left: 2px solid ${statusColor};">${g.station_name}</div>
                `,
                iconSize: [40, 50],
                iconAnchor: [20, 50]
            });

            const marker = L.marker([g.latitude, g.longitude], { icon }).addTo(map);
            marker.bindPopup(`
                <div style="font-family: 'Inter', sans-serif; padding: 12px; min-width: 260px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                        <h4 style="margin: 0; color: #38bdf8; display: flex; align-items: center; gap: 6px;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="2"><path d="M2 6c.6.5 1.2 1 2.5 1C7 7 7 5 9.5 5c2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/><path d="M2 12c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/></svg> RIVER TELEMETRY</h4>
                        <span style="background: ${statusColor}; color: #000; font-weight: 700; font-size: 10px; padding: 2px 6px; border-radius: 4px;">${g.status}</span>
                    </div>
                    <strong style="color: #fff; font-size: 13px;">${g.station_name}</strong>
                    <div style="font-size: 10px; color: #38bdf8; font-family: 'JetBrains Mono', monospace; margin-top: 3px;">${g.data_source || 'Hydrology Feed'}</div>
                    <div style="margin-top: 10px; font-size: 12px; color: #cbd5e1; display: grid; grid-template-columns: 1fr 1fr; gap: 6px;">
                        <div>Stage Baseline: <strong style="color: #fff;">${g.water_level_m} m</strong></div>
                        <div>Danger Mark: <strong style="color: #ef4444;">${g.danger_level_m} m</strong></div>
                        <div>GloFAS Flow: <strong style="color: #fff;">${g.flow_rate_cumecs} m³/s</strong></div>
                        <div>Surge Ratio: <strong style="color: ${statusColor};">${g.flood_ratio ? g.flood_ratio + 'x mean' : g.headroom_m + ' m headroom'}</strong></div>
                    </div>
                </div>
            `);
            gaugeMarkers.push(marker);
        });
    } catch (e) {
        console.warn('Failed to load river gauges:', e);
    }
}

// Load Citizen Ground-Truth Reports
async function loadCrowdReports() {
    try {
        const res = await fetch(`${API_BASE_URL}/crowd/reports`);
        if (!res.ok) return;
        const data = await res.json();

        crowdMarkers.forEach(m => map.removeLayer(m));
        crowdMarkers = [];

        data.reports.forEach(r => {
            const sevColor = getRiskColor(r.severity);
            const verifiedBadge = r.is_verified === 1 ? '<span style="color:#10b981;font-weight:600;">[VERIFIED]</span>' : '<span style="color:#f59e0b;font-weight:600;">[PENDING]</span>';
            const icon = L.divIcon({
                className: 'custom-marker',
                html: `
                    <div class="marker-pin crowd-pin" style="background: ${sevColor};">
                        <div class="marker-icon"></div>
                    </div>
                    <div class="marker-label" style="border-left: 2px solid ${sevColor};">Ground: ${r.report_type}</div>
                `,
                iconSize: [40, 50],
                iconAnchor: [20, 50]
            });

            const marker = L.marker([r.latitude, r.longitude], { icon }).addTo(map);
            marker.bindPopup(`
                <div style="font-family: 'Inter', sans-serif; padding: 12px; min-width: 250px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
                        <h4 style="margin: 0; color: #f43f5e;">CITIZEN OBSERVATION</h4>
                        <span style="font-size: 10px; color: ${r.is_verified === 1 ? '#10b981' : '#eab308'}; font-weight: 700;">${verifiedBadge}</span>
                    </div>
                    <div style="font-size: 12px; color: #94a3b8; margin-bottom: 6px;">${r.location_name} • <span style="color: ${sevColor}; font-weight: 700;">${r.severity}</span></div>
                    <p style="color: #fff; font-size: 12px; margin: 6px 0; background: rgba(255,255,255,0.05); padding: 8px; border-radius: 6px;">${r.description}</p>
                    <small style="color: #64748b; font-size: 10px;">Submitted: ${r.timestamp ? new Date(r.timestamp).toLocaleTimeString() : 'Just now'} by ${r.reporter_id || 'Citizen'}</small>
                </div>
            `);
            crowdMarkers.push(marker);
        });
    } catch (e) {
        console.warn('Failed to load crowd reports:', e);
    }
}

// Cached runtime demo_mode flag fetched once from /api/status (avoids noisy 501 polling)
let _orionDemoMode = null;

async function ensureDemoModeFlag() {
    if (_orionDemoMode !== null) return _orionDemoMode;
    try {
        const resp = await fetch(`${API_BASE_URL}/status`);
        if (resp.ok) {
            const data = await resp.json();
            _orionDemoMode = Boolean(data.demo_mode);
            return _orionDemoMode;
        }
    } catch (_err) {
        // Leave null so caller handles offline gracefully
    }
    return false;
}

function renderVehiclesDemoDisabledBadge() {
    if (document.getElementById('vehiclesDemoDisabledBadge')) return;
    const badge = document.createElement('div');
    badge.id = 'vehiclesDemoDisabledBadge';
    badge.setAttribute('role', 'status');
    badge.setAttribute(
        'style',
        'position:fixed;bottom:16px;right:16px;z-index:1000;background:#0F172A;border:1px solid rgba(245,158,11,0.45);border-radius:6px;padding:8px 12px;font-family:"JetBrains Mono",monospace;font-size:11px;color:#F8FAFC;'
    );
    badge.textContent = 'Fleet telemetry: Demo disabled (set DEMO_MODE=true)';
    document.body.appendChild(badge);
}

// Load Emergency Resources & Deployed Fleet
async function loadEmergencyResources() {
    try {
        const demoEnabled = await ensureDemoModeFlag();
        const resResp = await fetch(`${API_BASE_URL}/resources`);
        const vehResp = demoEnabled ? await fetch(`${API_BASE_URL}/vehicles/live`) : null;

        resourceMarkers.forEach(m => map.removeLayer(m));
        resourceMarkers = [];

        if (resResp.ok) {
            const data = await resResp.json();
            data.resources.forEach(r => {
                const typeIcon = r.type === 'shelter'
                    ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>'
                    : r.type === 'hospital'
                        ? '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 6v12"/><path d="M6 12h12"/></svg>'
                        : '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="m7.5 4.27 9 5.15"/><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/></svg>';
                const icon = L.divIcon({
                    className: 'custom-marker',
                    html: `
                        <div class="marker-pin resource-pin">
                            <div class="marker-icon">${typeIcon}</div>
                        </div>
                        <div class="marker-label">${r.name}</div>
                    `,
                    iconSize: [40, 50],
                    iconAnchor: [20, 50]
                });

                const marker = L.marker([r.latitude, r.longitude], { icon }).addTo(map);
                marker.bindPopup(`
                    <div style="font-family: 'Inter', sans-serif; padding: 12px;">
                        <h4 style="margin: 0 0 6px 0; color: #a78bfa;">${typeIcon} ${r.type.toUpperCase()}: ${r.name}</h4>
                        <div style="font-size: 12px; color: #cbd5e1;">Available Capacity: <strong style="color: #10b981;">${r.available_capacity} / ${r.capacity}</strong></div>
                        <div style="font-size: 12px; color: #cbd5e1;">Status: <strong style="color: #38bdf8;">${r.status}</strong></div>
                        <div style="font-size: 11px; color: #94a3b8; margin-top: 6px;">Hotline: ${r.contact_info || 'Local EOC Dispatch'}</div>
                    </div>
                `);
                resourceMarkers.push(marker);
            });
        }

        const existingVehBadge = document.getElementById('vehiclesDemoDisabledBadge');
        if (!vehResp) {
            renderVehiclesDemoDisabledBadge();
        } else if (vehResp.status === 501) {
            renderVehiclesDemoDisabledBadge();
            console.info('Vehicle telemetry: Demo disabled (set DEMO_MODE=true)');
        } else if (vehResp.ok) {
            if (existingVehBadge) existingVehBadge.remove();
            const data = await vehResp.json();
            data.vehicles.forEach(v => {
                const icon = L.divIcon({
                    className: 'custom-marker',
                    html: `
                        <div class="marker-pin resource-pin" style="background: linear-gradient(135deg, #06b6d4, #0284c7);">
                            <div class="marker-icon"></div>
                        </div>
                        <div class="marker-label">${v.vehicle_id} (${v.speed_kmh} km/h)</div>
                    `,
                    iconSize: [40, 50],
                    iconAnchor: [20, 50]
                });

                const marker = L.marker([v.latitude, v.longitude], { icon }).addTo(map);
                marker.bindPopup(`
                    <div style="font-family: 'Inter', sans-serif; padding: 12px;">
                        <h4 style="margin: 0 0 6px 0; color: #38bdf8;">LIVE GPS RESCUE TELEMETRY</h4>
                        <strong style="color: #fff; font-size: 13px;">${v.team} [${v.vehicle_id}]</strong>
                        <div style="font-size: 12px; color: #cbd5e1; margin-top: 6px;">Mission: ${v.mission}</div>
                        <div style="font-size: 12px; color: #38bdf8; margin-top: 4px;">Velocity: ${v.speed_kmh} km/h • Status: ${v.status}</div>
                    </div>
                `);
                resourceMarkers.push(marker);
            });
        }
    } catch (e) {
        console.warn('Failed to load emergency resources:', e);
    }
}

// Load Road Status & Hazard Blockages
async function loadRoadStatuses() {
    try {
        const res = await fetch(`${API_BASE_URL}/roads/status`);
        if (!res.ok) return;
        const data = await res.json();

        roadMarkers.forEach(m => map.removeLayer(m));
        roadMarkers = [];

        data.roads.forEach(rd => {
            if (rd.status === 'OPEN') return; // Only display alerts for obstacles/blockages
            const icon = L.divIcon({
                className: 'custom-marker',
                html: `
                    <div class="marker-pin road-pin">
                        <div class="marker-icon"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.5"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg></div>
                    </div>
                    <div class="marker-label">${rd.name}</div>
                `,
                iconSize: [40, 50],
                iconAnchor: [20, 50]
            });

            const marker = L.marker([rd.latitude, rd.longitude], { icon }).addTo(map);
            marker.bindPopup(`
                <div style="font-family: 'Inter', sans-serif; padding: 12px;">
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; gap: 8px;">
                        <h4 style="margin: 0; color: #fbbf24; display: flex; align-items: center; gap: 4px;"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fbbf24" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="4.93" y1="4.93" x2="19.07" y2="19.07"/></svg> ROAD OBSTRUCTION</h4>
                        <span style="background: #ef4444; color: #fff; font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 4px;">${rd.status}</span>
                    </div>
                    <strong style="color: #fff; font-size: 13px;">${rd.name}</strong>
                    <div style="font-size: 10px; color: #94a3b8; font-family: 'JetBrains Mono', monospace; margin-top: 2px;">Source: ${rd.source || 'verified_corridor'}</div>
                    <div style="font-size: 12px; color: #ef4444; margin-top: 4px;">${rd.reason}</div>
                    <div style="font-size: 11px; color: #38bdf8; margin-top: 6px; border-top: 1px solid rgba(255,255,255,0.1); padding-top: 6px;">
                         Advised Detour: ${rd.detour || 'None available'}
                    </div>
                </div>
            `);
            roadMarkers.push(marker);
        });
    } catch (e) {
        console.warn('Failed to load road statuses:', e);
    }
}

// Layer Toggle Handlers
function toggleGaugesLayer() {
    const show = document.getElementById('showGauges')?.checked ?? true;
    gaugeMarkers.forEach(m => show ? m.addTo(map) : map.removeLayer(m));
}

function toggleCrowdLayer() {
    const show = document.getElementById('showCrowdReports')?.checked ?? true;
    crowdMarkers.forEach(m => show ? m.addTo(map) : map.removeLayer(m));
}

function toggleResourcesLayer() {
    const show = document.getElementById('showResources')?.checked ?? true;
    resourceMarkers.forEach(m => show ? m.addTo(map) : map.removeLayer(m));
}

function toggleRoadsLayer() {
    const show = document.getElementById('showRoads')?.checked ?? true;
    roadMarkers.forEach(m => show ? m.addTo(map) : map.removeLayer(m));
}

// ═══════════════════════════════════════════════════════════════════
// CITIZEN INCIDENT REPORT MODAL
// ═══════════════════════════════════════════════════════════════════

function openCrowdReportModal() {
    const modal = document.getElementById('crowdReportModal');
    if (modal) modal.style.display = 'flex';
}

function closeCrowdReportModal() {
    const modal = document.getElementById('crowdReportModal');
    if (modal) modal.style.display = 'none';
}

function autoFillCurrentCoords() {
    if (navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(pos => {
            document.getElementById('crLat').value = pos.coords.latitude.toFixed(4);
            document.getElementById('crLon').value = pos.coords.longitude.toFixed(4);
            document.getElementById('crLocationName').value = `GPS Incident Pin [${pos.coords.latitude.toFixed(2)}, ${pos.coords.longitude.toFixed(2)}]`;
            if (typeof notificationSystem !== 'undefined') {
                notificationSystem.info('Acquired live GPS coordinates');
            }
        }, err => {
            // Default to Delhi or Mumbai coordinates
            document.getElementById('crLat').value = '28.6650';
            document.getElementById('crLon').value = '77.2490';
            document.getElementById('crLocationName').value = 'Yamuna Basin Sector';
        });
    }
}

async function submitCrowdReportForm(e) {
    e.preventDefault();
    const btn = document.getElementById('crSubmitBtn');
    btn.disabled = true;
    btn.innerText = 'TRANSMITTING TELEMETRY...';

    const payload = {
        location_name: document.getElementById('crLocationName').value,
        latitude: parseFloat(document.getElementById('crLat').value),
        longitude: parseFloat(document.getElementById('crLon').value),
        report_type: document.getElementById('crType').value,
        severity: document.getElementById('crSeverity').value,
        description: document.getElementById('crDescription').value,
        reporter_id: 'Citizen Field Telemetry'
    };

    try {
        const res = await fetch(`${API_BASE_URL}/crowd/report`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });

        if (res.ok) {
            closeCrowdReportModal();
            if (typeof notificationSystem !== 'undefined') {
                notificationSystem.success('Citizen observation transmitted and added to live map!', 4000);
            }
            await loadCrowdReports();
            document.getElementById('crowdReportForm').reset();
        } else {
            alert('Failed to submit ground observation.');
        }
    } catch (err) {
        console.error(err);
        alert('Server unreachable for ground observation submission.');
    } finally {
        btn.disabled = false;
        btn.innerText = 'TRANSMIT GROUND-TRUTH REPORT';
    }
}

// Toggle history markers
function toggleHistoryLayer() {
    const showHistory = document.getElementById('showHistory').checked;
    Object.values(markers).forEach(marker => {
        if (marker.isHistory) {
            if (showHistory) {
                marker.addTo(map);
            } else {
                map.removeLayer(marker);
            }
        }
    });
    updateMapStatistics();
}

// Update the 4-tier statistics numbers below the map
function updateMapStatistics() {
    let total = 0;
    let critical = 0;
    let high = 0;
    let moderate = 0;
    let safe = 0;

    Object.values(markers).forEach(marker => {
        if (map.hasLayer(marker)) {
            total++;
            const risk = marker.riskLevel?.toLowerCase();
            if (risk === 'critical') critical++;
            else if (risk === 'high') high++;
            else if (risk === 'moderate' || risk === 'medium') moderate++;
            else safe++;
        }
    });

    const totalEl = document.getElementById('totalLocations');
    const criticalEl = document.getElementById('criticalRiskZones');
    const highEl = document.getElementById('highRiskZones');
    const mediumEl = document.getElementById('mediumRiskZones');
    const safeEl = document.getElementById('safeZones');

    if (totalEl) totalEl.innerText = total;
    if (criticalEl) criticalEl.innerText = critical;
    if (highEl) highEl.innerText = high;
    if (mediumEl) mediumEl.innerText = moderate;
    if (safeEl) safeEl.innerText = safe;
}

// Hook all new telemetry layers into map startup
const oldInit = window.onload;
window.addEventListener('load', () => {
    loadRiverGauges();
    loadCrowdReports();
    loadEmergencyResources();
    loadRoadStatuses();
    loadLiveDisasters();
    // Poll live vehicles every 15s only when DEMO_MODE=true; otherwise refresh DB resources every 60s
    ensureDemoModeFlag().then((demoEnabled) => {
        if (demoEnabled) {
            setInterval(loadEmergencyResources, 15000);
        } else {
            setInterval(loadEmergencyResources, 60000);
        }
    });
});

document.head.appendChild(mapStyles);

// ═══════════════════════════════════════════════════════════════════
// LIVE DISASTERS OBSERVATIONAL FEED (GDACS / NASA EONET)
// Points (Epicenters), LineStrings (Cyclone Tracks), Polygons (Cones)
// ═══════════════════════════════════════════════════════════════════

async function loadLiveDisasters() {
    try {
        console.log("[LiveDisasters] Inquiring global live disaster telemetry...");
        const res = await fetch(`${API_BASE_URL}/live-disasters`);
        if (!res.ok) {
            console.warn(`[LiveDisasters] Endpoint responded with status ${res.status}`);
            return;
        }
        const geojson = await res.json();
        const features = geojson.features || [];

        liveDisastersLayer.clearLayers();
        liveDisasterMarkers = [];

        const geoJsonLayer = L.geoJSON(geojson, {
            style: function (feature) {
                const geomType = feature?.geometry?.type;
                if (geomType === 'LineString' || geomType === 'MultiLineString') {
                    return {
                        color: '#ef4444',
                        weight: 3,
                        opacity: 0.8,
                        lineCap: 'round',
                        lineJoin: 'round'
                    };
                } else if (geomType === 'Polygon' || geomType === 'MultiPolygon') {
                    return {
                        color: '#ef4444',
                        weight: 1.5,
                        fillColor: '#ef4444',
                        fillOpacity: 0.2,
                        opacity: 0.7
                    };
                }
            },
            pointToLayer: function (feature, latlng) {
                const props = feature.properties || {};
                const alertLevel = (props.alert_level || 'Orange').toUpperCase();
                let themeColor = '#f97316';
                let badgeBg = 'rgba(249, 115, 22, 0.15)';
                let pulseColor = '#f97316';

                if (alertLevel === 'RED' || alertLevel === 'CRITICAL') {
                    themeColor = '#ef4444';
                    badgeBg = 'rgba(239, 68, 68, 0.15)';
                    pulseColor = '#ef4444';
                } else if (alertLevel === 'GREEN' || alertLevel === 'LOW') {
                    themeColor = '#10b981';
                    badgeBg = 'rgba(16, 185, 129, 0.15)';
                    pulseColor = '#10b981';
                }

                // Clean Lucide-style vector SVG based on hazard type (No emojis!)
                const eventType = props.event_type || 'Disaster Event';
                const rawType = (props.raw_event_type || '').toUpperCase();
                let iconSvg = '';

                if (rawType.includes('TC') || eventType.toLowerCase().includes('cyclone') || eventType.toLowerCase().includes('storm')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><circle cx="12" cy="12" r="3"/><path d="M12 2a10 10 0 0 1 10 10 3 3 0 0 1-3 3 3 3 0 0 1-3-3 4 4 0 0 0-4-4"/><path d="M12 22a10 10 0 0 1-10-10 3 3 0 0 1 3-3 3 3 0 0 1 3 3 4 4 0 0 0 4 4"/></svg>`;
                } else if (rawType.includes('FL') || eventType.toLowerCase().includes('flood')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><path d="M2 6c.6.5 1.2 1 2.5 1C7 7 7 5 9.5 5c2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/><path d="M2 12c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/><path d="M2 18c.6.5 1.2 1 2.5 1 2.5 0 2.5-2 5-2 2.6 0 2.4 2 5 2 2.5 0 2.5-2 5-2 1.3 0 1.9.5 2.5 1"/></svg>`;
                } else if (rawType.includes('WF') || eventType.toLowerCase().includes('fire')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>`;
                } else if (rawType.includes('EQ') || eventType.toLowerCase().includes('quake')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><path d="M22 12h-4l-3 9L9 3l-3 9H2"/></svg>`;
                } else if (rawType.includes('VO') || eventType.toLowerCase().includes('volcano')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><path d="m8 3 4 8 5-5 5 15H2L8 3z"/></svg>`;
                } else if (rawType.includes('DR') || eventType.toLowerCase().includes('drought')) {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/></svg>`;
                } else {
                    iconSvg = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="${themeColor}" stroke-width="2.5"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>`;
                }

                const icon = L.divIcon({
                    className: 'live-disaster-marker-wrapper',
                    html: `
                        <div class="live-disaster-pulse" style="border-color: ${pulseColor};"></div>
                        <div class="live-disaster-pin" style="border: 1.5px solid ${themeColor};">
                            ${iconSvg}
                        </div>
                    `,
                    iconSize: [28, 28],
                    iconAnchor: [14, 14],
                    popupAnchor: [0, -14]
                });

                const marker = L.marker(latlng, { icon });
                liveDisasterMarkers.push(marker);
                return marker;
            },
            onEachFeature: function (feature, layer) {
                const props = feature.properties || {};
                const geomType = feature.geometry?.type;
                const alertLevel = (props.alert_level || 'Orange').toUpperCase();
                let themeColor = '#ef4444';
                if (alertLevel === 'ORANGE') themeColor = '#f97316';
                else if (alertLevel === 'GREEN') themeColor = '#10b981';

                const badgeBg = themeColor === '#ef4444' ? 'rgba(239, 68, 68, 0.15)' : 'rgba(249, 115, 22, 0.15)';
                const locDisplay = props.country ? `<span style="color: #94a3b8; font-size: 11px;"> • ${props.country}</span>` : '';
                const dateDisplay = props.from_date ? new Date(props.from_date).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' }) : 'Active Event';
                const reportLink = props.url ? `<a href="${props.url}" target="_blank" rel="noopener noreferrer" style="color: #00e5ff; text-decoration: none; font-size: 11px; font-weight: 600; display: inline-flex; align-items: center; gap: 4px; margin-top: 8px;">Official GDACS Dossier <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg></a>` : '';

                let badgeTitle = `${alertLevel} ALERT`;
                let subTypeLabel = props.event_type || 'Disaster Event';
                if (geomType === 'LineString' || geomType === 'MultiLineString') {
                    badgeTitle = 'CYCLONE TRACK';
                    subTypeLabel = `${props.event_type || 'Cyclone'} Track Vector`;
                } else if (geomType === 'Polygon' || geomType === 'MultiPolygon') {
                    badgeTitle = 'FORECAST CONE';
                    subTypeLabel = `${props.event_type || 'Cyclone'} Impact Envelope`;
                }

                layer.bindPopup(`
                    <div style="font-family: 'Inter', sans-serif; min-width: 250px; max-width: 320px; background: #0b1120; border-radius: 8px; padding: 14px; border: 1px solid rgba(255,255,255,0.08); box-shadow: 0 10px 25px rgba(0,0,0,0.5);">
                        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                            <span style="font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: ${themeColor}; background: ${badgeBg}; padding: 3px 8px; border-radius: 4px; border: 1px solid ${themeColor}40;">
                                ${badgeTitle}
                            </span>
                            <span style="font-size: 10px; color: #64748b; font-family: 'JetBrains Mono', monospace;">
                                ${props.source || 'GDACS'}
                            </span>
                        </div>
                        <h4 style="margin: 0 0 4px 0; color: #f8fafc; font-family: 'Plus Jakarta Sans', sans-serif; font-size: 14px; font-weight: 700; line-height: 1.3;">
                            ${props.name}
                        </h4>
                        <div style="font-size: 12px; color: #cbd5e1; margin-bottom: 8px;">
                            <strong style="color: #38bdf8;">${subTypeLabel}</strong>${locDisplay}
                        </div>
                        ${props.description ? `<p style="margin: 0 0 8px 0; font-size: 11px; color: #94a3b8; line-height: 1.4; border-left: 2px solid ${themeColor}; padding-left: 8px;">${props.description}</p>` : ''}
                        <div style="font-family: 'JetBrains Mono', monospace; font-size: 10px; color: #64748b; display: flex; justify-content: space-between; padding-top: 6px; border-top: 1px solid rgba(255,255,255,0.06);">
                            <span>${geomType.toUpperCase()} GEOMETRY</span>
                            <span>${dateDisplay}</span>
                        </div>
                        ${reportLink}
                    </div>
                `, {
                    className: 'tact-popup live-disaster-popup',
                    maxWidth: 340,
                    closeButton: true
                });
            }
        });

        geoJsonLayer.addTo(liveDisastersLayer);
        console.log(`[LiveDisasters] Loaded and plotted ${features.length} live features (points, tracks, and cones).`);
    } catch (err) {
        console.error('[LiveDisasters] Failed to load live disaster feed:', err);
    }
}

function toggleLiveDisastersLayer() {
    const show = document.getElementById('showLiveDisasters')?.checked ?? true;
    if (show) {
        if (!map.hasLayer(liveDisastersLayer)) {
            liveDisastersLayer.addTo(map);
        }
    } else {
        if (map.hasLayer(liveDisastersLayer)) {
            map.removeLayer(liveDisastersLayer);
        }
    }
    console.log(`[LiveDisasters] Layer visibility set to: ${show}`);
}

// Phase 1C: one-time event delegation for dynamic popup detail & retry buttons
document.addEventListener('click', (e) => {
    const retryBtn = e.target.closest('[data-map-action="retry-predict"]');
    if (retryBtn) {
        const lat = Number(retryBtn.dataset.lat);
        const lon = Number(retryBtn.dataset.lon);
        showWeatherForLocation(lat, lon, L.latLng(lat, lon));
        return;
    }
    const btn = e.target.closest('[data-map-action="view-detailed"]');
    if (!btn) return;
    viewDetailedAnalysis(btn.dataset.name, Number(btn.dataset.lat), Number(btn.dataset.lon));
});
