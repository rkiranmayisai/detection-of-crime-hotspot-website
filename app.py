"""Flask REST API and static asset server for CrimeWatch Telangana.

Supports SQLite-backed spatial & temporal queries, parameterized filtering,
Haversine radius search, live DBSCAN + KDE hotspot analytics, report ingestion,
and CSV export.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any
from flask import Flask, Response, jsonify, request, send_from_directory
import pandas as pd

from crime_cleaning import TELANGANA_BOUNDS, haversine_km
from db_manager import (
    DEFAULT_DB_PATH,
    init_db,
    insert_report,
    query_reports,
    query_sql_trends,
)
from spatial_analysis import analyze_crime_hotspots


BASE_DIR = Path(__file__).resolve().parent
CLEANING_REPORT_PATH = BASE_DIR / "cleaning_report.json"


def _extract_filters() -> dict[str, Any]:
    return {
        "crime_type": request.args.get("crime_type"),
        "zone_name": request.args.get("zone") or request.args.get("zone_name"),
        "severity": request.args.get("severity"),
        "start_date": request.args.get("start_date"),
        "end_date": request.args.get("end_date"),
        "hour_start": request.args.get("hour_start"),
        "hour_end": request.args.get("hour_end"),
        "cluster_id": request.args.get("cluster_id"),
    }


def create_app(db_path: str | Path | None = None) -> Flask:
    flask_app = Flask(__name__, static_folder=str(BASE_DIR), static_url_path="")
    active_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    init_db(active_db)

    @flask_app.route("/")
    def index():
        return send_from_directory(str(BASE_DIR), "index.html")

    @flask_app.route("/api/health", methods=["GET"])
    def health():
        trends = query_sql_trends(db_path=active_db)
        return jsonify(
            {
                "status": "ok",
                "database": active_db.name,
                "total_reports": trends["total_reports"],
                "latest_run": trends["latest_run"],
            }
        )

    @flask_app.route("/api/reports", methods=["GET"])
    def get_reports():
        try:
            reports = query_reports(_extract_filters(), db_path=active_db)
            return jsonify(reports)
        except ValueError as ve:
            return jsonify({"error": str(ve)}), 400

    @flask_app.route("/api/reports/nearby", methods=["GET"])
    def get_nearby_reports():
        try:
            lat = float(request.args.get("lat", ""))
            lng = float(request.args.get("lng", ""))
            radius_km = float(request.args.get("radius", 0.5))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric lat, lng, or radius parameter."}), 400

        if not (
            TELANGANA_BOUNDS["lat_min"] <= lat <= TELANGANA_BOUNDS["lat_max"]
            and TELANGANA_BOUNDS["lng_min"] <= lng <= TELANGANA_BOUNDS["lng_max"]
        ):
            return jsonify({"error": "Coordinates outside Telangana bounds."}), 400
        if not (0.05 <= radius_km <= 25.0):
            return jsonify({"error": "radius must be between 0.05 and 25.0 km."}), 400

        reports = query_reports(_extract_filters(), db_path=active_db)
        nearby: list[dict[str, Any]] = []
        for row in reports:
            dist = haversine_km(lat, lng, float(row["lat"]), float(row["lng"]))
            if dist <= radius_km:
                nearby.append({**row, "distance_km": round(dist, 3)})

        nearby.sort(key=lambda r: r["distance_km"])
        return jsonify(nearby)

    @flask_app.route("/api/reports", methods=["POST"])
    def add_report():
        data = request.get_json(silent=True) or {}
        try:
            record = insert_report(
                crime_type=data.get("crime_type", ""),
                lat=data.get("lat"),
                lng=data.get("lng"),
                description=data.get("description", ""),
                report_time=data.get("report_time"),
                db_path=active_db,
            )
            return jsonify({"message": "Report added successfully", "id": record["id"], "report": record}), 201
        except (TypeError, ValueError) as exc:
            return jsonify({"error": str(exc)}), 400

    @flask_app.route("/api/analytics", methods=["GET"])
    def get_analytics():
        filters = _extract_filters()
        try:
            eps_km = float(request.args.get("eps_km", 1.1))
            min_samples = int(request.args.get("min_samples", 12))
            bandwidth_km = float(request.args.get("bandwidth_km", 1.2))
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid spatial parameter values."}), 400

        if not (0.2 <= eps_km <= 10.0) or not (2 <= min_samples <= 100) or not (0.2 <= bandwidth_km <= 10.0):
            return jsonify({"error": "Spatial parameters out of supported ranges."}), 400

        rows = query_reports(filters, db_path=active_db)
        trends = query_sql_trends(filters, db_path=active_db)

        cleaning_report = None
        if CLEANING_REPORT_PATH.exists():
            cleaning_report = json.loads(CLEANING_REPORT_PATH.read_text(encoding="utf-8"))

        if len(rows) < 5:
            return jsonify(
                {
                    "total_reports": len(rows),
                    "trends": trends,
                    "cleaning": cleaning_report,
                    "dbscan": {"summary": {"n_clusters": 0, "clustered_incidents": 0, "noise_incidents": len(rows), "noise_pct": 100.0 if rows else 0.0, "clustered_pct": 0.0, "silhouette_score": None, "eps_km": eps_km, "min_samples": min_samples}, "clusters": [], "sensitivity": []},
                    "kde": {"summary": {"bandwidth_km": bandwidth_km, "kde_hotspot_incidents": 0, "kde_hotspot_pct": 0.0, "peak_raw_density": 0.0}, "grid_cells": [], "top_hotspots": []},
                    "comparison": {"total_incidents": len(rows), "both_hotspot": 0, "dbscan_only": 0, "kde_only": 0, "neither": len(rows), "agreement_pct": 100.0 if rows else 0.0, "jaccard_overlap_pct": 0.0, "comparison_guide": []},
                }
            )

        df = pd.DataFrame(rows)
        spatial_out = analyze_crime_hotspots(
            df,
            eps_km=eps_km,
            min_samples=min_samples,
            bandwidth_km=bandwidth_km,
        )
        return jsonify(
            {
                "total_reports": len(rows),
                "trends": trends,
                "cleaning": cleaning_report,
                "dbscan": spatial_out["dbscan"],
                "kde": spatial_out["kde"],
                "comparison": spatial_out["comparison"],
            }
        )

    @flask_app.route("/api/export/reports.csv", methods=["GET"])
    def export_reports_csv():
        rows = query_reports(_extract_filters(), db_path=active_db)
        df = pd.DataFrame(rows)
        buf = io.StringIO()
        df.to_csv(buf, index=False)
        return Response(
            buf.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="crime_reports_filtered.csv"'},
        )

    return flask_app


app = create_app()


if __name__ == "__main__":
    app.run(debug=True, port=5000)
