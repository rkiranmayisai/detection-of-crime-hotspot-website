/**
 * CrimeWatch Telangana Frontend
 * Supports both Flask + SQLite backend (/api/reports, /api/analytics)
 * and zero-backend GitHub Pages static mode (CRIME_DATA + static_analytics.json).
 */
(function () {
    'use strict';

    const map = L.map('map', { zoomControl: false }).setView([17.4100, 78.4680], 12);
    L.control.zoom({ position: 'bottomleft' }).addTo(map);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
        maxZoom: 19,
        attribution: '© OpenStreetMap',
    }).addTo(map);

    const CLUSTER_COLORS = [
        '#6366f1', '#10b981', '#f59e0b', '#ec4899',
        '#06b6d4', '#a855f7', '#eab308', '#3b82f6',
    ];

    let selectedLatLng = null;
    let markerSelection = null;
    let scanCircle = null;
    let heatLayer = null;
    let markersLayer = L.layerGroup().addTo(map);
    let clustersLayer = L.layerGroup().addTo(map);

    let isStaticMode =
        window.location.protocol === 'file:' ||
        window.location.hostname.includes('github.io');
    let currentTab = 'history';
    let staticAnalyticsCache = null;
    let currentFilteredReports = [];
    let activeCsvBlobUrl = null;

    let hourChartInst = null;
    let zoneChartInst = null;
    let typeChartInst = null;

    const filterTypeEl = document.getElementById('filter-type');
    const filterZoneEl = document.getElementById('filter-zone');
    const filterTimeEl = document.getElementById('filter-time');
    const layerModeEl = document.getElementById('layer-mode');
    const scanRadiusEl = document.getElementById('scan-radius');
    const exportBtn = document.getElementById('export-csv-btn');

    function haversineKm(lat1, lon1, lat2, lon2) {
        const R = 6371.0;
        const dlat = (lat2 - lat1) * Math.PI / 180;
        const dlon = (lon2 - lon1) * Math.PI / 180;
        const a =
            Math.sin(dlat / 2) ** 2 +
            Math.cos(lat1 * Math.PI / 180) *
            Math.cos(lat2 * Math.PI / 180) *
            Math.sin(dlon / 2) ** 2;
        return R * (2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a)));
    }

    function escapeHtml(text) {
        return String(text ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function getLocalReports() {
        const localAdditions = JSON.parse(localStorage.getItem('added_reports') || '[]');
        const dataset = typeof CRIME_DATA !== 'undefined' ? CRIME_DATA : [];
        return [...localAdditions, ...dataset];
    }

    function getActiveFilters() {
        const timeBucket = filterTimeEl.value;
        let hourStart = null;
        let hourEnd = null;
        if (timeBucket === 'morning') { hourStart = 6; hourEnd = 11; }
        else if (timeBucket === 'afternoon') { hourStart = 12; hourEnd = 17; }
        else if (timeBucket === 'evening') { hourStart = 18; hourEnd = 21; }

        return {
            crime_type: filterTypeEl.value,
            zone_name: filterZoneEl.value,
            time_bucket: timeBucket,
            hour_start: hourStart,
            hour_end: hourEnd,
        };
    }

    function matchesFilters(report, filters) {
        if (filters.crime_type !== 'ALL' && String(report.crime_type).toUpperCase() !== filters.crime_type) {
            return false;
        }
        if (filters.zone_name !== 'ALL' && String(report.zone_name) !== filters.zone_name) {
            return false;
        }
        const hr = Number(report.hour_of_day);
        if (filters.time_bucket === 'night') {
            if (!(hr >= 22 || hr <= 5)) return false;
        } else if (filters.hour_start !== null && filters.hour_end !== null) {
            if (hr < filters.hour_start || hr > filters.hour_end) return false;
        }
        return true;
    }

    function buildFilterQueryString(filters) {
        const params = new URLSearchParams();
        if (filters.crime_type !== 'ALL') params.set('crime_type', filters.crime_type);
        if (filters.zone_name !== 'ALL') params.set('zone', filters.zone_name);
        if (filters.hour_start !== null) params.set('hour_start', String(filters.hour_start));
        if (filters.hour_end !== null) params.set('hour_end', String(filters.hour_end));
        return params.toString();
    }

    function populateFilterDropdowns(reports) {
        const selectedType = filterTypeEl.value;
        const selectedZone = filterZoneEl.value;

        const types = [...new Set(reports.map(r => r.crime_type).filter(Boolean))].sort();
        const zones = [...new Set(reports.map(r => r.zone_name).filter(Boolean))].sort();

        filterTypeEl.innerHTML = '<option value="ALL">All Crime Types</option>' +
            types.map(t => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join('');
        filterZoneEl.innerHTML = '<option value="ALL">All Zones</option>' +
            zones.map(z => `<option value="${escapeHtml(z)}">${escapeHtml(z)}</option>`).join('');

        if (types.includes(selectedType)) filterTypeEl.value = selectedType;
        if (zones.includes(selectedZone)) filterZoneEl.value = selectedZone;
    }

    function setTab(tabName) {
        currentTab = tabName;
        const tabMap = {
            history: 'tab-history',
            compare: 'tab-compare',
            trends: 'tab-trends',
            report: 'tab-report',
        };
        const viewMap = {
            history: 'view-history',
            compare: 'view-compare',
            trends: 'view-trends',
            report: 'view-report',
        };
        Object.keys(tabMap).forEach(k => {
            document.getElementById(tabMap[k]).classList.toggle('active', k === tabName);
            document.getElementById(viewMap[k]).classList.toggle('hidden', k !== tabName);
        });
        if (tabName !== 'history' && scanCircle) {
            map.removeLayer(scanCircle);
        }
    }

    document.getElementById('tab-history').addEventListener('click', () => setTab('history'));
    document.getElementById('tab-compare').addEventListener('click', () => setTab('compare'));
    document.getElementById('tab-trends').addEventListener('click', () => setTab('trends'));
    document.getElementById('tab-report').addEventListener('click', () => setTab('report'));

    const selectionIcon = L.icon({
        iconUrl: 'https://cdn.rawgit.com/pointhi/leaflet-color-markers/master/img/marker-icon-2x-violet.png',
        shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/0.7.7/images/marker-shadow.png',
        iconSize: [25, 41],
        iconAnchor: [12, 41],
    });

    map.on('click', async function (e) {
        selectedLatLng = e.latlng;
        document.getElementById('lat-display').textContent = selectedLatLng.lat.toFixed(5);
        document.getElementById('lng-display').textContent = selectedLatLng.lng.toFixed(5);
        document.getElementById('lat-input').value = selectedLatLng.lat;
        document.getElementById('lng-input').value = selectedLatLng.lng;
        document.getElementById('submit-btn').disabled = false;

        if (markerSelection) map.removeLayer(markerSelection);
        markerSelection = L.marker(selectedLatLng, { icon: selectionIcon }).addTo(map);

        if (currentTab === 'history') {
            await fetchNearbyCrimes(selectedLatLng.lat, selectedLatLng.lng);
        }
    });

    async function fetchNearbyCrimes(lat, lng) {
        if (scanCircle) map.removeLayer(scanCircle);
        const radiusKm = parseFloat(scanRadiusEl.value || '0.5');

        scanCircle = L.circle([lat, lng], {
            color: '#818cf8',
            fillColor: '#818cf8',
            fillOpacity: 0.12,
            radius: radiusKm * 1000,
        }).addTo(map);

        const statusEl = document.getElementById('scan-status');
        statusEl.innerHTML = '<span class="scan-icon">⚡</span><span>Scanning area...</span>';
        statusEl.className = 'scan-status';

        let nearby = [];
        const filters = getActiveFilters();
        if (!isStaticMode) {
            try {
                const qs = buildFilterQueryString(filters);
                const url = `/api/reports/nearby?lat=${lat}&lng=${lng}&radius=${radiusKm}${qs ? '&' + qs : ''}`;
                const resp = await fetch(url);
                if (!resp.ok) throw new Error('API error');
                nearby = await resp.json();
            } catch (_) {
                isStaticMode = true;
            }
        }
        if (isStaticMode) {
            nearby = currentFilteredReports
                .map(r => ({ ...r, distance_km: haversineKm(lat, lng, Number(r.lat), Number(r.lng)) }))
                .filter(r => r.distance_km <= radiusKm)
                .sort((a, b) => a.distance_km - b.distance_km);
        }
        renderNearbyResults(nearby, lat, lng, radiusKm);
    }

    function renderNearbyResults(data, lat, lng, radiusKm) {
        const statusEl = document.getElementById('scan-status');
        const listEl = document.getElementById('incidents-list');
        listEl.innerHTML = '';

        showModal(data, lat, lng, radiusKm);

        if (data.length > 0) {
            statusEl.innerHTML = `<span class="scan-icon">⚠️</span><span>${data.length} incidents within ${(radiusKm * 1000).toFixed(0)}m.</span>`;
            statusEl.className = 'scan-status found';
            data.slice(0, 25).forEach(r => listEl.appendChild(createIncidentCard(r)));
        } else {
            statusEl.innerHTML = `<span class="scan-icon">🛡️</span><span>No incidents found within ${(radiusKm * 1000).toFixed(0)}m.</span>`;
            statusEl.className = 'scan-status empty';
        }
    }

    function createIncidentCard(report) {
        const domNode = document.createElement('div');
        domNode.className = 'incident-card';
        const clusterTag = Number(report.dbscan_cluster) >= 0
            ? `Cluster #${report.dbscan_cluster}`
            : 'Noise (-1)';
        domNode.innerHTML = `
            <div class="incident-header">
                <span class="incident-title">${escapeHtml(report.crime_type)}</span>
                <span class="incident-dist">${(Number(report.distance_km) * 1000).toFixed(0)}m</span>
            </div>
            <span class="incident-date">${escapeHtml(report.report_time)} • ${escapeHtml(report.zone_name || 'Hyderabad')} • ${clusterTag}</span>
            <p class="incident-desc">${escapeHtml(report.description || 'No description provided.')}</p>
        `;
        return domNode;
    }

    function showModal(data, lat, lng, radiusKm) {
        const modal = document.getElementById('details-modal');
        const summaryEl = document.getElementById('modal-summary');
        const modalListEl = document.getElementById('modal-incidents-list');
        modalListEl.innerHTML = '';

        if (data.length > 0) {
            summaryEl.innerHTML = `Found <strong>${data.length}</strong> incidents near <code>${lat.toFixed(4)}, ${lng.toFixed(4)}</code> (${(radiusKm * 1000).toFixed(0)}m radius).`;
            data.slice(0, 40).forEach(r => modalListEl.appendChild(createIncidentCard(r)));
        } else {
            summaryEl.innerHTML = `No matching incidents found near <code>${lat.toFixed(4)}, ${lng.toFixed(4)}</code> within ${(radiusKm * 1000).toFixed(0)}m.`;
        }
        modal.classList.remove('hidden');
    }

    document.getElementById('close-modal').addEventListener('click', () => {
        document.getElementById('details-modal').classList.add('hidden');
    });
    window.addEventListener('click', (e) => {
        const modal = document.getElementById('details-modal');
        if (e.target === modal) modal.classList.add('hidden');
    });

    function buildStaticAnalytics(reports) {
        const base = staticAnalyticsCache || {};
        const hours = Array.from({ length: 24 }, (_, h) => ({ hour: h, count: 0 }));
        const zoneCounts = new Map();
        const typeCounts = new Map();

        let dbHot = 0;
        let kdeHot = 0;
        let bothHot = 0;
        let dbOnly = 0;
        let kdeOnly = 0;

        const kdeThresh = base?.kde?.summary?.point_hotspot_threshold ?? 0.55;
        const clusterMap = new Map();

        for (const r of reports) {
            const hr = Number(r.hour_of_day);
            if (Number.isFinite(hr) && hr >= 0 && hr <= 23) hours[hr].count++;

            const z = r.zone_name || 'Unknown';
            zoneCounts.set(z, (zoneCounts.get(z) || 0) + 1);
            typeCounts.set(r.crime_type, (typeCounts.get(r.crime_type) || 0) + 1);

            const isDb = Number(r.dbscan_cluster) >= 0;
            const isKde = Number(r.kde_density || 0) >= kdeThresh;
            if (isDb) dbHot++;
            if (isKde) kdeHot++;
            if (isDb && isKde) bothHot++;
            else if (isDb && !isKde) dbOnly++;
            else if (!isDb && isKde) kdeOnly++;

            if (isDb) {
                const cid = Number(r.dbscan_cluster);
                if (!clusterMap.has(cid)) {
                    clusterMap.set(cid, { cid, rows: [] });
                }
                clusterMap.get(cid).rows.push(r);
            }
        }

        const clusters = [...clusterMap.values()].map(g => {
            const cLat = g.rows.reduce((s, r) => s + Number(r.lat), 0) / g.rows.length;
            const cLng = g.rows.reduce((s, r) => s + Number(r.lng), 0) / g.rows.length;
            const maxRad = Math.max(...g.rows.map(r => haversineKm(cLat, cLng, Number(r.lat), Number(r.lng))));
            const topType = [...g.rows.reduce((m, r) => m.set(r.crime_type, (m.get(r.crime_type) || 0) + 1), new Map()).entries()]
                .sort((a, b) => b[1] - a[1])[0]?.[0] || 'N/A';
            const topZone = g.rows[0]?.zone_name || `Cluster ${g.cid}`;
            return {
                cluster_id: g.cid,
                zone_label: topZone,
                incident_count: g.rows.length,
                share_pct: reports.length ? Math.round((g.rows.length / reports.length) * 1000) / 10 : 0,
                centroid_lat: cLat,
                centroid_lng: cLng,
                radius_km: Math.round(maxRad * 100) / 100,
                top_crime_type: topType,
            };
        }).sort((a, b) => b.incident_count - a.incident_count);

        const nTotal = reports.length;
        const neither = nTotal - bothHot - dbOnly - kdeOnly;
        const union = bothHot + dbOnly + kdeOnly;

        return {
            total_reports: nTotal,
            cleaning: base.cleaning || null,
            trends: {
                by_hour: hours,
                by_zone: [...zoneCounts.entries()].map(([zone_name, count]) => ({ zone_name, count })).sort((a, b) => b.count - a.count),
                by_crime_type: [...typeCounts.entries()].map(([crime_type, count]) => ({ crime_type, count })).sort((a, b) => b.count - a.count),
            },
            dbscan: {
                summary: {
                    eps_km: base?.dbscan?.summary?.eps_km ?? 1.1,
                    min_samples: base?.dbscan?.summary?.min_samples ?? 12,
                    n_clusters: clusters.length,
                    clustered_incidents: dbHot,
                    noise_incidents: nTotal - dbHot,
                    noise_pct: nTotal ? Math.round(((nTotal - dbHot) / nTotal) * 1000) / 10 : 0,
                    clustered_pct: nTotal ? Math.round((dbHot / nTotal) * 1000) / 10 : 0,
                    silhouette_score: base?.dbscan?.summary?.silhouette_score ?? null,
                },
                clusters,
            },
            kde: {
                summary: {
                    bandwidth_km: base?.kde?.summary?.bandwidth_km ?? 1.2,
                    kde_hotspot_incidents: kdeHot,
                    kde_hotspot_pct: nTotal ? Math.round((kdeHot / nTotal) * 1000) / 10 : 0,
                },
            },
            comparison: {
                total_incidents: nTotal,
                both_hotspot: bothHot,
                dbscan_only: dbOnly,
                kde_only: kdeOnly,
                neither,
                agreement_pct: nTotal ? Math.round(((bothHot + neither) / nTotal) * 1000) / 10 : 0,
                jaccard_overlap_pct: union ? Math.round((bothHot / union) * 1000) / 10 : 0,
                comparison_guide: base?.comparison?.comparison_guide || [],
            },
        };
    }

    function updateExportLink(filters, reports) {
        if (!isStaticMode) {
            if (activeCsvBlobUrl) {
                URL.revokeObjectURL(activeCsvBlobUrl);
                activeCsvBlobUrl = null;
            }
            const qs = buildFilterQueryString(filters);
            exportBtn.href = `/api/export/reports.csv${qs ? '?' + qs : ''}`;
            return;
        }
        const cols = ['id', 'crime_type', 'severity', 'zone_name', 'lat', 'lng', 'report_time', 'hour_of_day', 'day_of_week', 'dbscan_cluster', 'kde_density'];
        const escapeCell = v => {
            const s = String(v ?? '');
            return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
        };
        const csvLines = [cols.join(','), ...reports.map(r => cols.map(c => escapeCell(r[c])).join(','))];
        if (activeCsvBlobUrl) URL.revokeObjectURL(activeCsvBlobUrl);
        activeCsvBlobUrl = URL.createObjectURL(new Blob([csvLines.join('\n')], { type: 'text/csv;charset=utf-8;' }));
        exportBtn.href = activeCsvBlobUrl;
    }

    async function refreshDashboard() {
        const filters = getActiveFilters();
        let reports = [];
        let analytics = null;

        if (!isStaticMode) {
            try {
                const qs = buildFilterQueryString(filters);
                const [repResp, anaResp] = await Promise.all([
                    fetch(`/api/reports${qs ? '?' + qs : ''}`),
                    fetch(`/api/analytics${qs ? '?' + qs : ''}`),
                ]);
                if (!repResp.ok || !anaResp.ok) throw new Error('Flask API unavailable');
                reports = await repResp.json();
                analytics = await anaResp.json();
                document.getElementById('mode-badge').innerHTML = '<span class="dot"></span>SQLite + Flask API';
            } catch (_) {
                isStaticMode = true;
            }
        }

        if (isStaticMode) {
            if (!staticAnalyticsCache) {
                try {
                    const resp = await fetch('static_analytics.json');
                    if (resp.ok) staticAnalyticsCache = await resp.json();
                } catch (_) {
                    // Continue cleanly with CRIME_DATA alone on file://
                }
            }
            const allLocal = getLocalReports();
            if (filterTypeEl.options.length <= 1) populateFilterDropdowns(allLocal);
            reports = allLocal.filter(r => matchesFilters(r, filters));
            analytics = buildStaticAnalytics(reports);
            document.getElementById('mode-badge').innerHTML = '<span class="dot"></span>Static Analytics Mode';
        } else if (filterTypeEl.options.length <= 1) {
            const allResp = await fetch('/api/reports');
            if (allResp.ok) populateFilterDropdowns(await allResp.json());
        }

        currentFilteredReports = reports;
        updateExportLink(filters, reports);
        renderMapLayers(reports, analytics);
        renderHeaderStats(reports, analytics);
        renderComparisonPanel(analytics);
        renderTrendCharts(analytics);
    }

    function renderMapLayers(reports, analytics) {
        if (heatLayer) map.removeLayer(heatLayer);
        markersLayer.clearLayers();
        clustersLayer.clearLayers();

        const mode = layerModeEl.value;
        if (!reports.length) return;

        // 1. KDE Heatmap layer
        if (mode === 'both' || mode === 'kde') {
            const heatData = reports.map(r => [Number(r.lat), Number(r.lng), Math.max(0.35, Number(r.kde_density || 0.7))]);
            heatLayer = L.heatLayer(heatData, {
                radius: 26,
                blur: 18,
                maxZoom: 15,
                gradient: { 0.2: '#3b82f6', 0.45: '#10b981', 0.65: '#eab308', 0.82: '#f97316', 1.0: '#ef4444' },
            }).addTo(map);
        }

        // 2. DBSCAN Cluster circles
        if (mode === 'both' || mode === 'dbscan') {
            const clusters = analytics?.dbscan?.clusters || [];
            clusters.forEach((c, idx) => {
                const color = CLUSTER_COLORS[idx % CLUSTER_COLORS.length];
                const ring = L.circle([c.centroid_lat, c.centroid_lng], {
                    color,
                    fillColor: color,
                    fillOpacity: 0.14,
                    weight: 2,
                    dashArray: '5, 5',
                    radius: Math.max(350, Number(c.radius_km || 0.6) * 1000),
                });
                ring.bindPopup(
                    `<strong>DBSCAN Cluster #${c.cluster_id}</strong><br>` +
                    `${escapeHtml(c.zone_label)}<br>` +
                    `Incidents: <strong>${c.incident_count}</strong> (${c.share_pct}%)<br>` +
                    `Top Crime: ${escapeHtml(c.top_crime_type)}`
                );
                clustersLayer.addLayer(ring);
            });
        }

        // 3. Individual points
        reports.forEach(r => {
            const cid = Number(r.dbscan_cluster);
            const isClustered = cid >= 0;
            const color = isClustered ? CLUSTER_COLORS[cid % CLUSTER_COLORS.length] : '#64748b';
            const circle = L.circleMarker([Number(r.lat), Number(r.lng)], {
                radius: mode === 'dbscan' || mode === 'points' ? 5 : 3.5,
                fillColor: color,
                color: 'transparent',
                weight: 0,
                fillOpacity: mode === 'kde' ? 0.25 : 0.78,
            });
            circle.bindPopup(
                `<strong>${escapeHtml(r.crime_type)}</strong> (${escapeHtml(r.severity || 'Medium')})<br>` +
                `${escapeHtml(r.zone_name || 'Hyderabad')}<br>` +
                `DBSCAN: ${isClustered ? 'Cluster #' + cid : 'Noise (-1)'} • KDE: ${Number(r.kde_density || 0).toFixed(2)}<br>` +
                `<span style="font-size:0.78rem;opacity:0.8">${escapeHtml(r.report_time)}</span>`
            );
            markersLayer.addLayer(circle);
        });
    }

    function renderHeaderStats(reports, analytics) {
        document.getElementById('total-count').textContent = reports.length.toLocaleString();
        document.getElementById('cluster-count').textContent = analytics?.dbscan?.summary?.n_clusters ?? 0;
        const activeZones = new Set(reports.map(r => r.zone_name).filter(Boolean));
        document.getElementById('zone-count').textContent = activeZones.size;
        const agree = analytics?.comparison?.agreement_pct;
        document.getElementById('overlap-count').textContent = agree !== undefined ? `${agree}%` : '—';
    }

    function renderComparisonPanel(analytics) {
        const db = analytics?.dbscan?.summary || {};
        const kde = analytics?.kde?.summary || {};
        const cmp = analytics?.comparison || {};

        document.getElementById('compare-metrics-grid').innerHTML = `
            <div class="mini-kpi"><span>DBSCAN Clusters</span><strong>${db.n_clusters ?? 0}</strong></div>
            <div class="mini-kpi"><span>DBSCAN Noise (-1)</span><strong>${db.noise_pct ?? 0}%</strong></div>
            <div class="mini-kpi"><span>DBSCAN Silhouette</span><strong>${db.silhouette_score ?? 'N/A'}</strong></div>
            <div class="mini-kpi"><span>KDE Hotspot Share</span><strong>${kde.kde_hotspot_pct ?? 0}%</strong></div>
            <div class="mini-kpi"><span>Both Flagged</span><strong>${cmp.both_hotspot ?? 0}</strong></div>
            <div class="mini-kpi"><span>Method Agreement</span><strong>${cmp.agreement_pct ?? 0}%</strong></div>
        `;

        const clustersList = document.getElementById('dbscan-clusters-list');
        const clusters = analytics?.dbscan?.clusters || [];
        if (!clusters.length) {
            clustersList.innerHTML = '<p class="mini-note">No dense DBSCAN clusters found for the current filter selection.</p>';
        } else {
            clustersList.innerHTML = clusters.map((c, idx) => `
                <button type="button" class="cluster-row" data-lat="${c.centroid_lat}" data-lng="${c.centroid_lng}">
                    <span class="cluster-swatch" style="background:${CLUSTER_COLORS[idx % CLUSTER_COLORS.length]}"></span>
                    <div class="cluster-info">
                        <strong>#${c.cluster_id} • ${escapeHtml(c.zone_label)}</strong>
                        <small>${c.incident_count} crimes (${c.share_pct}%) • Top: ${escapeHtml(c.top_crime_type)}</small>
                    </div>
                    <span class="cluster-radius">${c.radius_km}km</span>
                </button>
            `).join('');
            clustersList.querySelectorAll('.cluster-row').forEach(btn => {
                btn.addEventListener('click', () => {
                    map.setView([Number(btn.dataset.lat), Number(btn.dataset.lng)], 14);
                });
            });
        }

        const guide = cmp.comparison_guide || [];
        document.getElementById('method-guide-list').innerHTML = guide.map(item => `
            <div class="guide-item">
                <strong>${escapeHtml(item.aspect)}</strong>
                <p><span class="tag-db">DBSCAN:</span> ${escapeHtml(item.dbscan)}</p>
                <p><span class="tag-kde">KDE:</span> ${escapeHtml(item.kde)}</p>
            </div>
        `).join('');
    }

    function renderTrendCharts(analytics) {
        const clean = analytics?.cleaning;
        const pillEl = document.getElementById('cleaning-summary-pill');
        if (clean) {
            pillEl.textContent = `Pandas Cleaned: ${clean.initial_rows} → ${clean.final_rows} valid rows (${clean.retention_rate_pct}% retained; removed ${clean.duplicate_rows_removed} duplicates, ${clean.invalid_or_oob_coords_removed} OOB coords).`;
        }

        const trends = analytics?.trends || {};
        const hours = trends.by_hour || [];
        const zones = (trends.by_zone || []).slice(0, 6);
        const types = (trends.by_crime_type || []).slice(0, 6);

        if (hourChartInst) hourChartInst.destroy();
        hourChartInst = new Chart(document.getElementById('hourChart').getContext('2d'), {
            type: 'line',
            data: {
                labels: hours.map(h => `${String(h.hour).padStart(2, '0')}h`),
                datasets: [{
                    label: 'Incidents',
                    data: hours.map(h => h.count),
                    borderColor: '#818cf8',
                    backgroundColor: 'rgba(129, 140, 248, 0.2)',
                    fill: true,
                    tension: 0.3,
                    pointRadius: 2,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    x: { ticks: { color: '#94a3b8', maxTicksLimit: 8 }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: '#94a3b8' }, grid: { color: 'rgba(255,255,255,0.06)' } },
                },
            },
        });

        if (zoneChartInst) zoneChartInst.destroy();
        zoneChartInst = new Chart(document.getElementById('zoneChart').getContext('2d'), {
            type: 'bar',
            data: {
                labels: zones.map(z => z.zone_name.split('&')[0].trim()),
                datasets: [{
                    data: zones.map(z => z.count),
                    backgroundColor: 'rgba(16, 185, 129, 0.8)',
                    borderRadius: 5,
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    x: { ticks: { color: '#94a3b8', font: { size: 10 } }, grid: { display: false } },
                    y: { beginAtZero: true, ticks: { color: '#94a3b8' }, grid: { color: 'rgba(255,255,255,0.06)' } },
                },
            },
        });

        if (typeChartInst) typeChartInst.destroy();
        typeChartInst = new Chart(document.getElementById('typeChart').getContext('2d'), {
            type: 'bar',
            data: {
                labels: types.map(t => t.crime_type),
                datasets: [{
                    data: types.map(t => t.count),
                    backgroundColor: 'rgba(245, 158, 11, 0.85)',
                    borderRadius: 5,
                }],
            },
            options: {
                indexAxis: 'y',
                responsive: true,
                maintainAspectRatio: false,
                plugins: { legend: { display: false } },
                scales: {
                    x: { beginAtZero: true, ticks: { color: '#94a3b8' }, grid: { color: 'rgba(255,255,255,0.06)' } },
                    y: { ticks: { color: '#94a3b8', font: { size: 10 } }, grid: { display: false } },
                },
            },
        });
    }

    // Filter listeners
    [filterTypeEl, filterZoneEl, filterTimeEl].forEach(el => {
        el.addEventListener('change', () => refreshDashboard());
    });
    layerModeEl.addEventListener('change', () => {
        refreshDashboard();
    });
    document.getElementById('reset-filters-btn').addEventListener('click', () => {
        filterTypeEl.value = 'ALL';
        filterZoneEl.value = 'ALL';
        filterTimeEl.value = 'ALL';
        layerModeEl.value = 'both';
        refreshDashboard();
    });
    scanRadiusEl.addEventListener('change', () => {
        if (selectedLatLng && currentTab === 'history') {
            fetchNearbyCrimes(selectedLatLng.lat, selectedLatLng.lng);
        }
    });

    // Report submission
    document.getElementById('report-form').addEventListener('submit', async (e) => {
        e.preventDefault();
        const submitBtn = document.getElementById('submit-btn');
        submitBtn.disabled = true;

        const newReport = {
            crime_type: document.getElementById('crime-type').value,
            description: document.getElementById('description').value,
            lat: parseFloat(document.getElementById('lat-input').value),
            lng: parseFloat(document.getElementById('lng-input').value),
        };

        try {
            if (!isStaticMode) {
                const resp = await fetch('/api/reports', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(newReport),
                });
                const resJson = await resp.json();
                if (!resp.ok) throw new Error(resJson.error || 'Server error');
                document.getElementById('status-message').innerHTML = '<span class="status-success">Saved to SQLite database!</span>';
            } else {
                const localAdditions = JSON.parse(localStorage.getItem('added_reports') || '[]');
                const now = new Date();
                localAdditions.unshift({
                    ...newReport,
                    id: Date.now(),
                    zone_name: 'Crowdsourced Pin',
                    severity: 'Medium',
                    report_time: now.toISOString().replace('T', ' ').slice(0, 19),
                    hour_of_day: now.getHours(),
                    dbscan_cluster: -1,
                    kde_density: 0.4,
                });
                localStorage.setItem('added_reports', JSON.stringify(localAdditions));
                document.getElementById('status-message').innerHTML = '<span class="status-success">Saved locally (static demo mode).</span>';
            }
            document.getElementById('report-form').reset();
            await refreshDashboard();
        } catch (err) {
            document.getElementById('status-message').innerHTML = `<span class="status-error">${escapeHtml(err.message)}</span>`;
        } finally {
            setTimeout(() => { document.getElementById('status-message').innerHTML = ''; }, 3500);
            submitBtn.disabled = false;
        }
    });

    refreshDashboard();
})();
