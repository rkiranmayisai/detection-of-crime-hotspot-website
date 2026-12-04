# Power BI Crime Hotspot Dashboard Setup Guide

Import the star-schema CSV exports generated under `exports/` into Power BI Desktop.

## 1. Tables to Import (`Get Data -> Text/CSV`)
1. `exports/fact_crime_reports.csv` — Cleaned crime incidents with zone, severity, temporal fields, DBSCAN cluster ID, and KDE intensity.
2. `exports/dim_zones.csv` — Hyderabad urban zone reference table and coordinates.
3. `exports/dim_dbscan_clusters.csv` — Discovered DBSCAN cluster centroids, radius, and top crime type.
4. `exports/dim_kde_hotspots.csv` — Spatial KDE grid cells with normalized density and risk tiers.

## 2. Data Model Relationships
- `dim_zones[zone_id]` (1) -> `fact_crime_reports[zone_id]` (*)
- `dim_dbscan_clusters[cluster_id]` (1) -> `fact_crime_reports[dbscan_cluster]` (*) *(note: `-1` represents noise/unclustered points)*

## 3. Measures & Visuals
1. Create a `_Measures` table and copy the DAX measures from [`DAX_Measures.dax`](DAX_Measures.dax).
2. **Page 1 — Spatial Hotspots (DBSCAN vs. KDE)**:
   - KPI Cards: `Total Crime Incidents`, `Active DBSCAN Clusters`, `DBSCAN Noise Rate %`, `Method Agreement %`
   - Map Visual 1 (DBSCAN): `lat`, `lng`, Legend = `dbscan_cluster`
   - Map Visual 2 (KDE): `dim_kde_hotspots[lat]`, `dim_kde_hotspots[lng]`, Size/Color = `intensity`
3. **Page 2 — Temporal & Zone Trends**:
   - Line Chart: `Total Crime Incidents` by `hour_of_day`
   - Bar Chart: `Total Crime Incidents` by `zone_name` and `crime_type`
   - Slicers: `crime_type`, `severity`, `zone_name`, `day_of_week`, `report_date`
