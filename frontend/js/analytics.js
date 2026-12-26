// ================================================
// ORION - Analytics Page Logic
// Verified model metrics and genuine SQLite telemetry
// ================================================

document.addEventListener('DOMContentLoaded', () => {
    loadVerifiedAnalytics();
});

async function loadVerifiedAnalytics() {
    try {
        const [summaryRes, metricsRes] = await Promise.all([
            fetch(`${API_BASE_URL}/analytics/summary`),
            fetch(`${API_BASE_URL}/models/metrics`)
        ]);

        const summary = summaryRes.ok ? await summaryRes.json() : {};
        const metrics = metricsRes.ok ? await metricsRes.json() : {};
        const hazards = metrics.hazards || {};
        const hazardValues = Object.values(hazards);

        const retiredHonestAps = hazardValues
            .filter(m => m.ml_retirement && !m.ml_retirement.structural_assumption && typeof m.ml_retirement.pr_auc === 'number')
            .map(m => m.ml_retirement.pr_auc);
        const activePrAucs = hazardValues
            .filter(m => typeof m.pr_auc === 'number' && m.method !== 'rule')
            .map(m => m.pr_auc);
        const apPool = activePrAucs.length ? activePrAucs : retiredHonestAps;
        const meanPrAuc = apPool.length
            ? (apPool.reduce((acc, v) => acc + v, 0) / apPool.length) * 100
            : null;

        const elMean = document.getElementById('kpiMeanPrAuc');
        const elPreds = document.getElementById('kpiTotalPredictions');
        const elElev = document.getElementById('kpiElevatedRisks');
        const elTest = document.getElementById('kpiTestSamples');

        if (elMean) elMean.textContent = meanPrAuc != null ? `${meanPrAuc.toFixed(1)}%` : '--';
        if (elPreds) elPreds.textContent = (summary.total_predictions ?? 0).toLocaleString();
        if (elElev) elElev.textContent = (summary.high_risk_count ?? 0).toLocaleString();
        if (elTest) elTest.textContent = metrics.test_samples ? metrics.test_samples.toLocaleString() : '--';

        const metricSub = document.getElementById('kpiMetricSub');
        const monitoredSub = document.getElementById('kpiMonitoredSub');
        const scopeSub = document.getElementById('kpiScopeSub');
        if (metricSub && metrics.test_period) {
            metricSub.textContent = activePrAucs.length
                ? `Holdout: ${metrics.test_period}`
                : `Historical diagnostic AP (${retiredHonestAps.length} hazards, ${metrics.test_period})`;
        }
        if (monitoredSub && summary.monitored_locations != null) monitoredSub.textContent = `${summary.monitored_locations} Tracked Cities`;
        if (scopeSub && metrics.feature_count) scopeSub.textContent = `${metrics.feature_count} Diagnostic Features`;

        renderHazardCountsChart(summary);
        renderRiskDistributionChart(summary);
        renderModelMetricsChart(hazards);
        renderActivityRows(summary.recent_activity || []);
        renderModelPerformanceCards(metrics);
    } catch (e) {
        console.error('[ORION Analytics] Load failed:', e);
    }
}

function renderHazardCountsChart(summary) {
    const canvas = document.getElementById('trendChart');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const labels = ['Fire', 'Flood', 'Cyclone', 'Heatwave', 'Landslide', 'Drought', 'Storm Surge', 'Lightning'];
    const counts = [
        summary.fire_alerts || 0,
        summary.flood_alerts || 0,
        summary.cyclone_alerts || 0,
        summary.heatwave_alerts || 0,
        summary.landslide_alerts || 0,
        summary.drought_alerts || 0,
        summary.storm_surge_alerts || 0,
        summary.lightning_alerts || 0
    ];

    new Chart(ctx, {
        type: 'bar',
        data: {
            labels,
            datasets: [{
                label: 'SQLite Prediction Records by Primary Threat',
                data: counts,
                backgroundColor: 'rgba(0, 229, 255, 0.35)',
                borderColor: '#00e5ff',
                borderWidth: 1.5,
                borderRadius: 4
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { labels: { color: '#cbd5e1' } } },
            scales: {
                y: { beginAtZero: true, grid: { color: 'rgba(255,255,255,0.06)' }, ticks: { color: '#94a3b8', precision: 0 } },
                x: { grid: { display: false }, ticks: { color: '#94a3b8' } }
            }
        }
    });
}

function renderRiskDistributionChart(summary) {
    const canvas = document.getElementById('distributionChart');
    if (!canvas) return;
    const total = summary.total_predictions || 0;
    const elevated = Math.min(summary.high_risk_count || 0, total);
    const baseline = Math.max(0, total - elevated);

    new Chart(canvas.getContext('2d'), {
        type: 'doughnut',
        data: {
            labels: ['Low / Moderate Records', 'High / Critical Records'],
            datasets: [{
                data: [baseline, elevated],
                backgroundColor: ['#10b981', '#ef4444'],
                borderWidth: 0
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { position: 'bottom', labels: { color: '#cbd5e1' } } }
        }
    });
}

function renderModelMetricsChart(hazards) {
    const canvas = document.getElementById('regionChart');
    if (!canvas) return;
    const keys = Object.keys(hazards);
    const labels = keys.map(k => k.toUpperCase());
    const prAuc = keys.map(k => {
        const m = hazards[k];
        if (typeof m.pr_auc === 'number' && m.method !== 'rule') return Number((m.pr_auc * 100).toFixed(1));
        const ret = m.ml_retirement;
        if (ret && !ret.structural_assumption && typeof ret.pr_auc === 'number') {
            return Number((ret.pr_auc * 100).toFixed(1));
        }
        return null;
    });
    const rocAuc = keys.map(k => {
        const m = hazards[k];
        if (typeof m.roc_auc === 'number' && m.method !== 'rule') return Number((m.roc_auc * 100).toFixed(1));
        const ret = m.ml_retirement;
        if (ret && !ret.structural_assumption && typeof ret.roc_auc === 'number') {
            return Number((ret.roc_auc * 100).toFixed(1));
        }
        return null;
    });

    new Chart(canvas.getContext('2d'), {
        type: 'bar',
        data: {
            labels,
            datasets: [
                { label: 'Historical Test PR-AUC (%)', data: prAuc, backgroundColor: '#00e5ff' },
                { label: 'Historical Test ROC-AUC (%)', data: rocAuc, backgroundColor: '#64748b' }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { position: 'bottom', labels: { color: '#cbd5e1' } } },
            scales: {
                y: { min: 0, max: 100, grid: { color: 'rgba(255,255,255,0.06)' }, ticks: { color: '#94a3b8' } },
                x: { grid: { display: false }, ticks: { color: '#94a3b8' } }
            }
        }
    });
}

function renderActivityRows(items) {
    const tableContainer = document.querySelector('.activity-table');
    if (!tableContainer) return;
    const header = tableContainer.querySelector('.table-header').outerHTML;

    if (!items.length) {
        tableContainer.innerHTML = header + `
            <div class="table-row">
                <div style="grid-column: 1 / -1; color: #94a3b8;">No scan records stored in SQLite yet. Run an analysis in Prediction Tool or Map to log real telemetry.</div>
            </div>`;
        return;
    }

    const rows = items.map(item => `
        <div class="table-row">
            <div>${escapeHtml(item.timestamp)}</div>
            <div>${escapeHtml(item.location)}</div>
            <div>${escapeHtml(item.event)}</div>
            <div><span class="badge ${escapeHtml((item.risk || 'low').toLowerCase())}">${escapeHtml(item.risk || 'LOW')}</span></div>
            <div>${escapeHtml(item.confidence || '--')}</div>
        </div>
    `).join('');

    tableContainer.innerHTML = header + rows;
}

function renderModelPerformanceCards(metrics) {
    const grid = document.getElementById('modelPerformanceGrid');
    const periodEl = document.getElementById('modelEvalPeriod');
    if (periodEl && metrics.test_period) {
        periodEl.textContent = `Temporal Holdout ${metrics.test_period}`;
    }
    if (!grid) return;

    const hazards = metrics.hazards || {};
    const entries = Object.entries(hazards);
    if (!entries.length) {
        grid.innerHTML = `<div class="performance-card"><h3>Metrics Unavailable</h3><p style="color:#94a3b8;">Generate verified holdout metrics via train_real_models.py.</p></div>`;
        return;
    }

    const cards = entries.map(([name, m]) => {
        const isRetired = m.pr_auc === null || m.method === 'rule';
        if (isRetired) {
            const ret = m.ml_retirement || {};
            const statusLabel = m.experimental
                ? '<span style="color:#f59e0b; font-size:11px; font-weight:700;">[EXPERIMENTAL]</span>'
                : '<span style="color:#94a3b8; font-size:11px; font-weight:700;">[EXPERIMENTAL]</span>';

            let bodyHtml = '';
            let barPct = 0;
            if (ret.structural_assumption) {
                bodyHtml = `
                    <div class="metric-row"><span>Method:</span><strong>Experimental Rule Engine</strong></div>
                    <div class="metric-row"><span>Evaluation Status:</span><strong>Deterministic rule check</strong></div>
                    <div style="font-size:11px; color:#94a3b8; margin-top:6px;">${escapeHtml(m.label_method || 'Deterministic rule check (untested with independent labels).')}</div>
                `;
            } else if (typeof ret.pr_auc === 'number') {
                const prPct = (ret.pr_auc * 100).toFixed(2);
                const rocPct = typeof ret.roc_auc === 'number' ? `${(ret.roc_auc * 100).toFixed(2)}%` : 'N/A';
                const precPct = typeof ret.precision_at_0_5 === 'number' ? `${(ret.precision_at_0_5 * 100).toFixed(2)}%` : 'N/A';
                const recPct = typeof ret.recall_at_0_5 === 'number' ? `${(ret.recall_at_0_5 * 100).toFixed(2)}%` : 'N/A';
                const brier = typeof ret.brier === 'number' ? ret.brier.toFixed(4) : '--';
                barPct = Math.min(100, Number(prPct));
                bodyHtml = `
                    <div class="metric-row"><span>Method:</span><strong>Experimental Rule Engine</strong></div>
                    <div class="metric-row"><span>Historical Test PR-AUC:</span><strong>${prPct}%</strong></div>
                    <div class="metric-row"><span>Historical Test ROC-AUC:</span><strong>${rocPct}</strong></div>
                    <div class="metric-row"><span>Precision / Recall @ 0.5:</span><strong>${precPct} / ${recPct}</strong></div>
                    <div class="metric-row"><span>Historical Test Brier:</span><strong>${brier}</strong></div>
                    <div style="font-size:11px; color:#94a3b8; margin-top:6px;">Diagnostic source: ${ret.label_source_at_retirement || 'Independent catalog'}</div>
                `;
            } else {
                bodyHtml = `
                    <div class="metric-row"><span>Method:</span><strong>Experimental Rule Engine</strong></div>
                    <div style="font-size:11px; color:#94a3b8; margin-top:6px;">${m.label_method || 'Deterministic rule check.'}</div>
                `;
            }

            return `
                <div class="performance-card">
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                        <h3 style="margin:0; text-transform:capitalize;">${name} — Experimental Rule Engine</h3>
                        ${statusLabel}
                    </div>
                    ${bodyHtml}
                    <div class="performance-bar" style="margin-top:8px;">
                        <div class="performance-fill" style="width: ${barPct}%"></div>
                    </div>
                </div>
            `;
        }

        const prPct = ((m.pr_auc || 0) * 100).toFixed(2);
        const rocPct = ((m.roc_auc || 0) * 100).toFixed(2);
        const precPct = ((m.precision || 0) * 100).toFixed(2);
        const recPct = ((m.recall || 0) * 100).toFixed(2);
        const farPct = ((m.false_alarm_rate || 0) * 100).toFixed(2);
        const brier = typeof m.brier_score === 'number' ? m.brier_score.toFixed(4) : '--';
        const statusLabel = m.experimental
            ? '<span style="color:#f59e0b; font-size:11px; font-weight:700;">[EXPERIMENTAL]</span>'
            : '<span style="color:#94a3b8; font-size:11px; font-weight:700;">[EXPERIMENTAL]</span>';

        return `
            <div class="performance-card">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                    <h3 style="margin:0; text-transform:capitalize;">${name} — Experimental Rule Engine</h3>
                    ${statusLabel}
                </div>
                <div class="metric-row"><span>PR-AUC:</span><strong>${prPct}%</strong></div>
                <div class="metric-row"><span>ROC-AUC:</span><strong>${rocPct}%</strong></div>
                <div class="metric-row"><span>Precision / Recall:</span><strong>${precPct}% / ${recPct}%</strong></div>
                <div class="metric-row"><span>False Alarm Rate:</span><strong>${farPct}%</strong></div>
                <div class="metric-row"><span>Brier Score:</span><strong>${brier}</strong></div>
                <div style="font-size:11px; color:#94a3b8; margin-top:6px;">Scope: ${m.eval_scope || 'Global Holdout'}</div>
                <div class="performance-bar" style="margin-top:8px;">
                    <div class="performance-fill" style="width: ${Math.min(100, Number(prPct))}%"></div>
                </div>
            </div>
        `;
    });

    cards.push(`
        <div class="performance-card">
            <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
                <h3 style="margin:0;">Physics &amp; Telemetry Hazards</h3>
                <span style="color:#00e5ff; font-size:11px; font-weight:700;">[RULE ENGINE]</span>
            </div>
            <div class="metric-row"><span>Wildfire:</span><strong>NASA FIRMS + FWI</strong></div>
            <div class="metric-row"><span>Landslide:</span><strong>SRTM Slope + Soil H2O</strong></div>
            <div class="metric-row"><span>Storm Surge:</span><strong>Pressure + Wind Setup</strong></div>
            <div class="metric-row"><span>Lightning:</span><strong>Open-Meteo CAPE / LI (Experimental)</strong></div>
            <div style="font-size:11px; color:#94a3b8; margin-top:6px;">Deterministic physical thresholds &amp; live remote sensing (no fabricated offline AUC).</div>
        </div>
    `);

    grid.innerHTML = cards.join('');
}
