# CrimeWatch Telangana — Spatial Crime Hotspot Detection & Analytics

[![Python](https://img.shields.io/badge/Python-3.10+-blue?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/API-Flask-000000?style=for-the-badge&logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![SQLite](https://img.shields.io/badge/Database-SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Scikit-Learn](https://img.shields.io/badge/Spatial_ML-DBSCAN_%26_KDE-F7931E?style=for-the-badge&logo=scikitlearn&logoColor=white)](https://scikit-learn.org/)
[![Power BI](https://img.shields.io/badge/BI-Power_BI_Ready-F2C811?style=for-the-badge&logo=powerbi&logoColor=black)](POWER_BI_SETUP_GUIDE.md)

**Live Static Demo:** https://rkiranmayisai.github.io/detection-of-crime-hotspot-website/

An end-to-end **Data Engineering & Spatial Analytics** platform for analyzing urban crime reports across Hyderabad, Telangana. The project combines Pandas data validation, a normalized SQLite analytical database, **Haversine DBSCAN clustering**, **Kernel Density Estimation (KDE)** hotspot mapping, temporal/zone trend analytics, Power BI star-schema exports, and an interactive Flask + Leaflet web dashboard (with zero-backend GitHub Pages support).

---

## 1. Architecture & Workflow

```text
Raw Crime Logs (hyderabad_crime_raw.csv — 1,092 rows)
        │
        ▼
[1] Pandas Cleaning & Validation (crime_cleaning.py)
    • Remove missing crime_type (8), out-of-bounds/NaN coords (10),
      invalid timestamps (6), and duplicates (18) → 1,050 clean rows (96.15%)
    • Normalize casing, map severity tiers, enrich nearest Hyderabad zone & hour/day
        │
        ▼
[2] Spatial Hotspot Modeling (spatial_analysis.py)
    • Haversine DBSCAN (eps = 1.1 km, min_samples = 12) → 7 clusters + 9.52% noise
    • Haversine Gaussian KDE (bandwidth = 1.2 km, 36×36 grid) → continuous density surface
    • Method Agreement & Jaccard Overlap Comparison (69.52% agreement)
        │
        ▼
[3] Normalized SQLite Persistence & SQL Analytics (db_manager.py → database.db)
    • Tables: zones, reports, hotspot_runs + indexed SQL GROUP BY trend queries
        │
        ├──► Flask REST API + Interactive Leaflet UI (app.py, index.html, app.js)
        ├──► Static GitHub Pages Mode (static_analytics.json, crime_data.js)
        └──► Power BI Star Schema + DAX + Figures (exports/*.csv, DAX_Measures.dax, figures/*.png)
```

---

## 2. Data Cleaning & Validation Summary

Running `python pipeline.py` executes [`clean_crime_data()`](crime_cleaning.py) on `hyderabad_crime_raw.csv`:

| Validation Check | Count |
|---|---:|
| Initial raw records | 1,092 |
| Missing/blank `crime_type` removed | 8 |
| Out-of-bounds / non-numeric coordinates removed | 10 |
| Unparseable timestamps removed | 6 |
| Spatial-temporal duplicate rows removed | 18 |
| **Final validated records retained** | **1,050 (96.15%)** |
| Unique crime categories / Hyderabad zones | 14 types / 8 zones |
| Date span covered | `2026-01-16` to `2026-04-15` |

---

## 3. DBSCAN vs. Kernel Density Estimation (KDE) Comparison

Both methods are implemented with exact **great-circle (Haversine)** distances in [`spatial_analysis.py`](spatial_analysis.py):

- **DBSCAN (`eps = 1.1 km`, `min_samples = 12`)**: Discovered **7 dense spatial clusters** covering **950 incidents (90.48%)**, isolated **100 scattered points (9.52%)** as noise (`-1`), and achieved a **Haversine Silhouette Score of `0.6936`** on clustered points.
- **KDE (`bandwidth = 1.2 km`, Gaussian kernel, `36×36` grid)**: Produced a continuous city-wide risk intensity surface; **630 incidents (60.0%)** fall above the `0.4531` normalized density contour (`hotspot_quantile = 0.40`).
- **Cross-Method Agreement**: **69.52% overall agreement** (`66.32%` Jaccard hotspot overlap).

### Parameter Sensitivity Sweep (`min_samples = 12`)

| `eps_km` | Clusters Discovered | Noise Share (%) | Silhouette Score |
|---:|---:|---:|---:|
| 0.6 km | 8 | 25.52% | 0.7017 |
| 0.8 km | 7 | 13.14% | 0.7095 |
| 1.0 km | 7 | 10.38% | 0.6986 |
| **1.1 km** | **7** | **9.52%** | **0.6936** |
| 1.3 km | 6 | 7.71% | 0.6255 |
| 1.6 km | 3 | 6.19% | 0.4976 |

### When to Use DBSCAN vs. KDE

| Comparison Dimension | DBSCAN Clustering | Kernel Density Estimation (KDE) |
|---|---|---|
| **Output** | Discrete cluster IDs (`0..6`) plus explicit noise label (`-1`) | Continuous density intensity (`0.0–1.0`) across a spatial grid |
| **Noise Handling** | Filters isolated scatter as `-1` so random incidents don't create false hotspots | Smooths isolated points into low-intensity tails |
| **Shape & Corridor Behavior** | Captures arbitrary-shaped dense pockets (e.g., merging adjacent Ameerpet & Banjara Hills corridors at `1.1 km`) | Smoothly highlights peak core intensity gradients without hard borders |
| **Best Used For** | Assigning discrete patrol beats, counting distinct hotspot zones, anomaly filtering | Heatmaps, continuous citizen risk lookup, spotting gradual risk corridors |

![DBSCAN vs KDE Comparison](figures/01_dbscan_vs_kde_comparison.png)

---

## 4. Spatial & Temporal Crime Trends (SQLite Analytics)

SQL queries in [`db_manager.py`](db_manager.py) aggregate trends directly from `database.db`:

- **Peak Time Window**: Activity rises steadily through late afternoon and peaks during evening hours (**18:00–21:00**, led by `18:00` with `104` reports and `19:00` with `102`).
- **Top DBSCAN Clusters**:
  - **Cluster #2 — Ameerpet & Panjagutta corridor**: `229` incidents (`21.81%`, top category `CHEATING`)
  - **Cluster #1 — HITEC City & Madhapur**: `165` incidents (`15.71%`, top category `CYBERCRIME`)
  - **Cluster #0 — Charminar & Old City**: `150` incidents (`14.29%`, top category `THEFT`)
  - **Cluster #4 — Secunderabad & Begumpet**: `132` incidents (`12.57%`, top category `TRAFFIC VIOLATION`)
  - **Cluster #3 — Dilsukhnagar & LB Nagar**: `108` incidents (`10.29%`, top category `BURGLARY`)

![Temporal Crime Trends](figures/02_temporal_crime_trends.png)
![Zone and Crime Breakdown](figures/03_zone_and_type_breakdown.png)

---

## 5. Flask API & Interactive Features

[`app.py`](app.py) replaces local-only static lookup with a parameterized SQLite REST API:

| Endpoint | Description |
|---|---|
| `GET /` | Serves the interactive Leaflet + Chart.js dashboard (`index.html`) |
| `GET /api/health` | Database connectivity, report count, and latest hotspot run summary |
| `GET /api/reports` | SQL-filtered reports (`crime_type`, `zone`, `severity`, `start_date`, `end_date`, `hour_start`, `hour_end`, `cluster_id`) |
| `GET /api/reports/nearby` | Validated Haversine radius search (`lat`, `lng`, `radius` in `0.05..25.0 km`) |
| `POST /api/reports` | Validates coordinates within Telangana bounds, maps zone/severity, inserts into SQLite |
| `GET /api/analytics` | Live SQL temporal/zone aggregations + dynamic DBSCAN (`eps_km`, `min_samples`) & KDE (`bandwidth_km`) + comparison metrics |
| `GET /api/export/reports.csv` | Downloads filtered cleaned records as CSV |

On static hosts (like GitHub Pages), [`app.js`](app.js) automatically loads precomputed `static_analytics.json` and `crime_data.js` so all filters, DBSCAN/KDE overlays, charts, radius scans, and CSV exports continue working in-browser.

---

## 6. Repository Structure & Power BI Exports

```text
detection-of-crime-hotspot-website/
├── app.py                     # Flask REST API + static file server
├── crime_cleaning.py          # Pandas cleaning, validation & synthetic benchmark generator
├── db_manager.py              # Normalized SQLite schema (zones, reports, hotspot_runs) + SQL queries
├── spatial_analysis.py        # Haversine DBSCAN, Gaussian KDE & method comparison
├── pipeline.py                # End-to-end batch runner (DB + Power BI exports + charts + static JSON)
├── seed_db.py                 # Convenience script invoking pipeline.py
├── test_crime_pipeline.py     # Automated unittest suite (isolated temporary DB)
├── index.html / app.js / style.css
├── crime_data.js              # Embedded static records for GitHub Pages fallback
├── static_analytics.json      # Precomputed DBSCAN, KDE, comparison & SQL trend metrics
├── telangana_dataset.csv      # Original 150-row Telangana seed CSV
├── hyderabad_crime_raw.csv    # Reproducible 1,092-row raw benchmark CSV (with dirty anomalies)
├── database.db                # Normalized SQLite database
├── exports/                   # Power BI star-schema CSVs (fact_crime_reports, dim_zones, dim_dbscan_clusters, dim_kde_hotspots)
├── figures/                   # Generated Matplotlib/Seaborn analytical plots
├── DAX_Measures.dax           # Power BI DAX KPIs
└── POWER_BI_SETUP_GUIDE.md    # Power BI model relationships & page layout guide
```

---

## 7. Data Sources & Limitations (Important)

- **Synthetic / Benchmark Data**: Both `hyderabad_crime_raw.csv` (1,092 simulated records around 8 Hyderabad hubs, `seed=42`) and `telangana_dataset.csv` (150 seeded sample records) are **synthetic datasets** created for spatial analytics demonstration—they are **not** official Telangana Police FIR records and must not be used for real-world operational policing or safety guarantees.
- **Crowdsourced Reporting Bias**: Live user-submitted reports (`POST /api/reports`) are unverified crowdsourced pins; hotspot density reflects *where incidents are reported*, which can over-represent high-footfall or digitally active areas.
- **Spatial Parameter Sensitivity**: DBSCAN cluster boundaries depend on `eps_km` and `min_samples`, while KDE smoothness depends on `bandwidth_km`; changing these scales alters cluster merges and hotspot contours.

---

## 8. Getting Started & Testing

```bash
pip install -r requirements.txt
python pipeline.py              # Rebuild database.db, Power BI exports, static JSON & charts
python app.py                   # Start Flask dashboard at http://localhost:5000
python -m unittest -v test_crime_pipeline.py
```
