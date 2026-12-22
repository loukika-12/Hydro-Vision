document.addEventListener('DOMContentLoaded', () => {
    const API_BASE = '/api';

    // State
    let currentLocation = 'Hyderabad';
    let trendChart, featureChart, metricsChart, map;
    let suitabilityLayer = null;

    // Elements
    const locSelect = document.getElementById('location-select');
    const navItems = document.querySelectorAll('.list-group-item');
    const sections = document.querySelectorAll('.content-section');

    // Initialize
    async function init() {
        await loadLocations();
        setupNavigation();
        setupMap();
        updateDashboard();
    }

    async function loadLocations() {
        try {
            const res = await fetch(`${API_BASE}/locations`);
            const locations = await res.json();
            if (!locations.includes(currentLocation)) currentLocation = locations[0];
            locSelect.innerHTML = locations.map(loc =>
                `<option value="${loc}" ${loc === currentLocation ? 'selected' : ''}>${loc}</option>`
            ).join('');

            locSelect.addEventListener('change', (e) => {
                currentLocation = e.target.value;
                updateDashboard();
            });
        } catch (e) { console.error("Error loading locations", e); }
    }

    function setupNavigation() {
        navItems.forEach(item => {
            item.addEventListener('click', (e) => {
                e.preventDefault();
                let target = item.id.replace('nav-', 'content-');
                // Water Availability / Risk views reuse the dashboard section
                // (KPIs + trend are the water-availability and risk view).
                if (!document.getElementById(target)) target = 'content-dashboard';

                // Update active class
                navItems.forEach(i => i.classList.remove('active'));
                item.classList.add('active');

                // Switch sections
                sections.forEach(s => s.classList.add('d-none'));
                document.getElementById(target).classList.remove('d-none');

                // Update Title
                document.getElementById('page-title').innerText = item.innerText.trim();

                if(target === 'content-gis') {
                    setTimeout(() => map.invalidateSize(), 200);
                    updateMapLayer('suitability');
                }
                if(target === 'content-alerts') loadAlerts();
                if(target === 'content-metrics') loadMetrics();
            });
        });
    }

    function setupMap() {
        map = L.map('gis-map').setView([17.3850, 78.4867], 11);
        L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
            attribution: '© OpenStreetMap'
        }).addTo(map);
    }

    async function updateDashboard() {
        // 1. Update KPIs & Prediction
        try {
            const res = await fetch(`${API_BASE}/prediction/${currentLocation}`);
            const data = await res.json();

            document.getElementById('kpi-availability').innerText = `${data.predicted_availability}%`;
            document.getElementById('avail-progress').style.width = `${data.predicted_availability}%`;
            document.getElementById('kpi-risk').innerText = data.risk_level;

            const riskBadge = document.getElementById('risk-badge');
            riskBadge.innerText = data.risk_level;
            riskBadge.className = `badge badge-risk-${data.risk_level.toLowerCase()}`;

            // Real latest observations from the database (no mock values).
            const hist = await (await fetch(`${API_BASE}/water-data/${currentLocation}`)).json();
            const latest = Array.isArray(hist) ? hist[0] : null;
            document.getElementById('kpi-gw').innerText = latest && latest.groundwater_level != null
                ? `${Number(latest.groundwater_level).toFixed(1)} m${latest.groundwater_imputed ? ' (state median)' : ''}`
                : '-- m (no station)';
            document.getElementById('kpi-res').innerText = latest && latest.reservoir_water_level_m != null
                ? `${Number(latest.reservoir_water_level_m).toFixed(1)} m level`
                : (latest && latest.reservoir_storage != null ? `${Number(latest.reservoir_storage).toFixed(1)}%` : '--% (no series)');
        } catch (e) { console.error("KPI update error", e); }

        // 2. Update Trend Chart
        updateTrendChart();

        // 3. Update Feature Chart
        updateFeatureChart();
    }

    async function updateTrendChart() {
        try {
            const res = await fetch(`${API_BASE}/water-data/${currentLocation}`);
            const data = await res.json();

            const labels = data.map(d => d.date.split('T')[0]).reverse();
            const values = data.map(d => d.availability).reverse();

            if(trendChart) trendChart.destroy();

            const ctx = document.getElementById('trendChart').getContext('2d');
            trendChart = new Chart(ctx, {
                type: 'line',
                data: {
                    labels: labels,
                    datasets: [{
                        label: 'Water Availability Index (%)',
                        data: values,
                        borderColor: '#0dcaf0',
                        backgroundColor: 'rgba(13, 202, 240, 0.1)',
                        fill: true,
                        tension: 0.4
                    }]
                },
                options: {
                    responsive: true,
                    plugins: { legend: { display: false } },
                    scales: { y: { beginAtZero: true, max: 100 } }
                }
            });
        } catch (e) { console.error("Trend chart error", e); }
    }

    async function loadAlerts() {
        const el = document.getElementById('alerts-list');
        try {
            const alerts = await (await fetch(`${API_BASE}/alerts`)).json();
            el.innerHTML = alerts.length ? alerts.map(a => `
                <div class="col-md-4 mb-3"><div class="card border-0 shadow-sm h-100">
                    <div class="card-body">
                        <span class="badge badge-risk-${(a.risk_level||'').toLowerCase()}">${a.risk_level}</span>
                        <h6 class="mt-2">${a.location}</h6>
                        <p class="small mb-1">Predicted availability: ${a.predicted_value ?? '--'}%</p>
                        <p class="small mb-1">${a.message || ''}</p>
                        <p class="small text-muted mb-0">Action: ${a.recommended_action || 'See message'}</p>
                    </div></div></div>`).join('')
                : '<div class="col-12"><p>No active alerts.</p></div>';
        } catch (e) { el.innerHTML = '<div class="col-12"><p>Alerts unavailable.</p></div>'; }
    }

    async function loadMetrics() {
        const ctx = document.getElementById('metricsChart').getContext('2d');
        try {
            const metrics = await (await fetch(`${API_BASE}/model-metrics`)).json();
            const m = metrics[0] || {};
            if (metricsChart) metricsChart.destroy();
            metricsChart = new Chart(ctx, {
                type: 'bar',
                data: { labels: ['MAE', 'RMSE', 'R2'],
                    datasets: [{ label: m.model || 'XGBoost (test holdout >=2025)',
                        data: [m.mae ?? 0, m.rmse ?? 0, m.r2 ?? 0],
                        backgroundColor: '#0dcaf0' }] },
                options: { responsive: true, plugins: { legend: { display: true } },
                    scales: { y: { beginAtZero: true } } }
            });
        } catch (e) { console.error('Metrics error', e); }
    }

    async function updateFeatureChart() {
        // Actual importances from the trained model (GET /api/feature-importance).
        let features = [], importance = [];
        try {
            const info = await (await fetch(`${API_BASE}/feature-importance`)).json();
            const imp = info.feature_importance || {};
            const sorted = Object.entries(imp).sort((a, b) => b[1] - a[1]).slice(0, 8);
            features = sorted.map(s => s[0]); importance = sorted.map(s => s[1]);
        } catch (e) { console.error('Feature importance error', e); }

        if(featureChart) featureChart.destroy();

        const ctx = document.getElementById('featureChart').getContext('2d');
        featureChart = new Chart(ctx, {
            type: 'bar',
            data: {
                labels: features,
                datasets: [{
                    label: 'Importance',
                    data: importance,
                    backgroundColor: '#0dcaf0'
                }]
            },
            options: {
                indexAxis: 'y',
                responsive: true,
                plugins: { legend: { display: false } },
                scales: { x: { beginAtZero: true, max: 1 } }
            }
        });
    }

    // GIS Layer Logic
    window.updateMapLayer = async function(type) {
        if(suitabilityLayer) map.removeLayer(suitabilityLayer);

        try {
            const res = await fetch(`${API_BASE}/gis/suitability`);
            const sites = await res.json();

            suitabilityLayer = L.layerGroup();
            sites.forEach(site => {
                const color = site.score > 70 ? 'green' : site.score > 40 ? 'orange' : 'red';
                L.circleMarker([site.lat, site.lon], {
                    radius: 8,
                    fillColor: color,
                    color: '#fff',
                    weight: 1,
                    opacity: 1,
                    fillOpacity: 0.8
                }).bindPopup(`
                    <strong>Suitability: ${site.class}</strong><br>
                    Score (derived): ${site.score}%<br>
                    ${site.district ? `District: ${site.district}<br>` : ''}
                    ${site.groundwater_depth_m != null ? `GW depth (NWIC obs): ${site.groundwater_depth_m} m<br>` : ''}
                    ${site.rainfall_annual_mm != null ? `Rainfall (NASA mean): ${Math.round(site.rainfall_annual_mm)} mm/yr` : ''}
                `).addTo(suitabilityLayer);
            });

            suitabilityLayer.addTo(map);
        } catch (e) { console.error("GIS map error", e); }
    };

    init();
});
