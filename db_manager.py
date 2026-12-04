"""SQLite database persistence, normalized schema, and parameterized SQL
analytics queries for CrimeWatch Telangana.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Any, Iterator
import pandas as pd

from crime_cleaning import HYDERABAD_ZONES, assign_nearest_zone, SEVERITY_MAP, TELANGANA_BOUNDS


DEFAULT_DB_PATH = Path(__file__).resolve().parent / "database.db"


@contextmanager
def get_connection(db_path: str | Path = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db(db_path: str | Path = DEFAULT_DB_PATH) -> None:
    """Create normalized tables (zones, reports, hotspot_runs) and spatial/temporal indexes."""
    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS zones (
                zone_id INTEGER PRIMARY KEY,
                zone_name TEXT NOT NULL UNIQUE,
                center_lat REAL NOT NULL,
                center_lng REAL NOT NULL,
                district TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                crime_type TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'Medium',
                description TEXT,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                zone_id INTEGER,
                zone_name TEXT,
                report_time TEXT NOT NULL,
                report_date TEXT,
                hour_of_day INTEGER,
                day_of_week TEXT,
                is_weekend INTEGER DEFAULT 0,
                dbscan_cluster INTEGER DEFAULT -1,
                is_dbscan_hotspot INTEGER DEFAULT 0,
                kde_density REAL DEFAULT 0.0,
                source TEXT DEFAULT 'Crowdsourced',
                FOREIGN KEY (zone_id) REFERENCES zones(zone_id)
            )
            """
        )
        # Migrate legacy reports table if upgrading an existing database.db
        existing_cols = {
            row["name"] for row in cur.execute("PRAGMA table_info(reports)").fetchall()
        }
        migrations = [
            ("severity", "TEXT NOT NULL DEFAULT 'Medium'"),
            ("zone_id", "INTEGER"),
            ("zone_name", "TEXT"),
            ("report_date", "TEXT"),
            ("hour_of_day", "INTEGER"),
            ("day_of_week", "TEXT"),
            ("is_weekend", "INTEGER DEFAULT 0"),
            ("dbscan_cluster", "INTEGER DEFAULT -1"),
            ("is_dbscan_hotspot", "INTEGER DEFAULT 0"),
            ("kde_density", "REAL DEFAULT 0.0"),
            ("source", "TEXT DEFAULT 'Crowdsourced'"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                cur.execute(f"ALTER TABLE reports ADD COLUMN {col_name} {col_def}")

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS hotspot_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                total_records INTEGER NOT NULL,
                dbscan_eps_km REAL NOT NULL,
                dbscan_min_samples INTEGER NOT NULL,
                dbscan_clusters INTEGER NOT NULL,
                dbscan_noise_pct REAL NOT NULL,
                dbscan_silhouette REAL,
                kde_bandwidth_km REAL NOT NULL,
                kde_peak_density REAL NOT NULL,
                method_overlap_pct REAL NOT NULL
            )
            """
        )

        # Indexes for fast analytical filtering
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reports_crime_type ON reports(crime_type)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reports_zone_name ON reports(zone_name)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reports_date ON reports(report_date)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reports_hour ON reports(hour_of_day)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_reports_cluster ON reports(dbscan_cluster)")

        # Seed zones reference table
        for z in HYDERABAD_ZONES:
            cur.execute(
                """
                INSERT OR REPLACE INTO zones (zone_id, zone_name, center_lat, center_lng, district)
                VALUES (?, ?, ?, ?, ?)
                """,
                (z["zone_id"], z["zone_name"], z["lat"], z["lng"], z["district"]),
            )
        conn.commit()


def replace_reports(df: pd.DataFrame, db_path: str | Path = DEFAULT_DB_PATH) -> int:
    """Replace all records in the SQLite reports table with a cleaned DataFrame."""
    init_db(db_path)
    cols = [
        "crime_type",
        "severity",
        "description",
        "lat",
        "lng",
        "zone_id",
        "zone_name",
        "report_time",
        "report_date",
        "hour_of_day",
        "day_of_week",
        "is_weekend",
        "dbscan_cluster",
        "is_dbscan_hotspot",
        "kde_density",
        "source",
    ]
    insert_df = df.copy()
    if "dbscan_cluster" not in insert_df.columns:
        insert_df["dbscan_cluster"] = -1
    if "is_dbscan_hotspot" not in insert_df.columns:
        insert_df["is_dbscan_hotspot"] = 0
    if "kde_density" not in insert_df.columns:
        insert_df["kde_density"] = 0.0

    records = insert_df[cols].to_records(index=False).tolist()
    placeholders = ", ".join(["?"] * len(cols))
    col_sql = ", ".join(cols)

    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM reports")
        cur.execute("DELETE FROM sqlite_sequence WHERE name = 'reports'")
        cur.executemany(f"INSERT INTO reports ({col_sql}) VALUES ({placeholders})", records)
        conn.commit()
    return len(records)


def log_hotspot_run(summary: dict[str, Any], db_path: str | Path = DEFAULT_DB_PATH) -> int:
    """Persist metadata for a DBSCAN + KDE spatial analysis run."""
    init_db(db_path)
    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO hotspot_runs (
                created_at, total_records, dbscan_eps_km, dbscan_min_samples,
                dbscan_clusters, dbscan_noise_pct, dbscan_silhouette,
                kde_bandwidth_km, kde_peak_density, method_overlap_pct
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                int(summary["total_records"]),
                float(summary["dbscan_eps_km"]),
                int(summary["dbscan_min_samples"]),
                int(summary["dbscan_clusters"]),
                float(summary["dbscan_noise_pct"]),
                summary.get("dbscan_silhouette"),
                float(summary["kde_bandwidth_km"]),
                float(summary["kde_peak_density"]),
                float(summary["method_overlap_pct"]),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)


def _build_filter_clause(filters: dict[str, Any] | None = None) -> tuple[str, list[Any]]:
    """Construct parameterized WHERE clause for interactive SQL filtering."""
    if not filters:
        return "", []

    clauses: list[str] = []
    params: list[Any] = []

    crime_type = filters.get("crime_type")
    if crime_type and str(crime_type).upper() != "ALL":
        clauses.append("crime_type = ?")
        params.append(str(crime_type).strip().upper())

    zone_name = filters.get("zone_name")
    if zone_name and str(zone_name).upper() != "ALL":
        clauses.append("zone_name = ?")
        params.append(str(zone_name).strip())

    severity = filters.get("severity")
    if severity and str(severity).upper() != "ALL":
        clauses.append("severity = ?")
        params.append(str(severity).strip().title())

    start_date = filters.get("start_date")
    if start_date:
        clauses.append("report_date >= ?")
        params.append(str(start_date).strip())

    end_date = filters.get("end_date")
    if end_date:
        clauses.append("report_date <= ?")
        params.append(str(end_date).strip())

    hour_start = filters.get("hour_start")
    if hour_start is not None and str(hour_start) != "":
        clauses.append("hour_of_day >= ?")
        params.append(int(hour_start))

    hour_end = filters.get("hour_end")
    if hour_end is not None and str(hour_end) != "":
        clauses.append("hour_of_day <= ?")
        params.append(int(hour_end))

    cluster_id = filters.get("cluster_id")
    if cluster_id is not None and str(cluster_id).upper() not in ("", "ALL"):
        clauses.append("dbscan_cluster = ?")
        params.append(int(cluster_id))

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where_sql, params


def query_reports(
    filters: dict[str, Any] | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Query filtered crime reports from SQLite."""
    where_sql, params = _build_filter_clause(filters)
    sql = f"""
        SELECT id, crime_type, severity, description, lat, lng, zone_id, zone_name,
               report_time, report_date, hour_of_day, day_of_week, is_weekend,
               dbscan_cluster, is_dbscan_hotspot, kde_density, source
        FROM reports
        {where_sql}
        ORDER BY report_time DESC, id DESC
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def query_sql_trends(
    filters: dict[str, Any] | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Compute crime trends by location (zone), category, hour of day, day of week,
    and daily timeline directly via parameterized SQL aggregations.
    """
    where_sql, params = _build_filter_clause(filters)

    with get_connection(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM reports {where_sql}", params).fetchone()[0]

        by_type = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT crime_type, severity, COUNT(*) AS count
                FROM reports
                {where_sql}
                GROUP BY crime_type, severity
                ORDER BY count DESC
                """,
                params,
            ).fetchall()
        ]

        by_zone = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT zone_name,
                       COUNT(*) AS count,
                       ROUND(AVG(kde_density), 4) AS avg_kde,
                       SUM(CASE WHEN is_dbscan_hotspot = 1 THEN 1 ELSE 0 END) AS hotspot_incidents
                FROM reports
                {where_sql}
                GROUP BY zone_name
                ORDER BY count DESC
                """,
                params,
            ).fetchall()
        ]

        by_hour = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT hour_of_day AS hour, COUNT(*) AS count
                FROM reports
                {where_sql}
                GROUP BY hour_of_day
                ORDER BY hour_of_day ASC
                """,
                params,
            ).fetchall()
        ]

        by_weekday = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT day_of_week, COUNT(*) AS count
                FROM reports
                {where_sql}
                GROUP BY day_of_week
                """,
                params,
            ).fetchall()
        ]

        daily_trend = [
            dict(r)
            for r in conn.execute(
                f"""
                SELECT report_date AS date, COUNT(*) AS count
                FROM reports
                {where_sql}
                GROUP BY report_date
                ORDER BY report_date ASC
                """,
                params,
            ).fetchall()
        ]

        latest_run = conn.execute(
            "SELECT * FROM hotspot_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()

    # Order weekdays Mon -> Sun
    weekday_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    wd_map = {r["day_of_week"]: r["count"] for r in by_weekday}
    ordered_weekdays = [{"day_of_week": d, "count": wd_map.get(d, 0)} for d in weekday_order]

    # Ensure 0..23 hours are represented cleanly
    hr_map = {int(r["hour"]): int(r["count"]) for r in by_hour if r["hour"] is not None}
    ordered_hours = [{"hour": h, "count": hr_map.get(h, 0)} for h in range(24)]

    return {
        "total_reports": int(total),
        "by_crime_type": by_type,
        "by_zone": by_zone,
        "by_hour": ordered_hours,
        "by_weekday": ordered_weekdays,
        "daily_trend": daily_trend,
        "latest_run": dict(latest_run) if latest_run else None,
    }


def insert_report(
    crime_type: str,
    lat: float,
    lng: float,
    description: str = "",
    report_time: str | None = None,
    source: str = "Crowdsourced User",
    db_path: str | Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Validate and insert a new user-submitted crime report into SQLite."""
    clean_type = str(crime_type or "").strip().upper()
    if not clean_type:
        raise ValueError("crime_type is required.")

    lat_val = float(lat)
    lng_val = float(lng)
    if not (
        TELANGANA_BOUNDS["lat_min"] <= lat_val <= TELANGANA_BOUNDS["lat_max"]
        and TELANGANA_BOUNDS["lng_min"] <= lng_val <= TELANGANA_BOUNDS["lng_max"]
    ):
        raise ValueError(
            "Coordinates fall outside the supported Telangana bounding box "
            f"(lat {TELANGANA_BOUNDS['lat_min']}..{TELANGANA_BOUNDS['lat_max']}, "
            f"lng {TELANGANA_BOUNDS['lng_min']}..{TELANGANA_BOUNDS['lng_max']})."
        )

    dt = (
        datetime.strptime(report_time.strip(), "%Y-%m-%d %H:%M:%S")
        if report_time
        else datetime.now()
    )
    zone_id, zone_name = assign_nearest_zone(lat_val, lng_val)
    severity = SEVERITY_MAP.get(clean_type, "Medium")
    clean_desc = (description or "").strip() or "No description provided."

    record = {
        "crime_type": clean_type,
        "severity": severity,
        "description": clean_desc,
        "lat": round(lat_val, 6),
        "lng": round(lng_val, 6),
        "zone_id": zone_id,
        "zone_name": zone_name,
        "report_time": dt.strftime("%Y-%m-%d %H:%M:%S"),
        "report_date": dt.strftime("%Y-%m-%d"),
        "hour_of_day": dt.hour,
        "day_of_week": dt.strftime("%A"),
        "is_weekend": 1 if dt.weekday() >= 5 else 0,
        "dbscan_cluster": -1,
        "is_dbscan_hotspot": 0,
        "kde_density": 0.0,
        "source": source,
    }

    init_db(db_path)
    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO reports (
                crime_type, severity, description, lat, lng, zone_id, zone_name,
                report_time, report_date, hour_of_day, day_of_week, is_weekend,
                dbscan_cluster, is_dbscan_hotspot, kde_density, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(record.values()),
        )
        conn.commit()
        record["id"] = int(cur.lastrowid)
    return record
