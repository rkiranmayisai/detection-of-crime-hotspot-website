"""Automated test suite for data cleaning, SQLite queries, Haversine DBSCAN,
KDE hotspot estimation, comparison metrics, and Flask API endpoints.
Uses isolated temporary databases so repository artifacts are never mutated.
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
import pandas as pd

from app import create_app
from crime_cleaning import clean_crime_data, generate_synthetic_crime_dataset
from db_manager import insert_report, query_reports, query_sql_trends, replace_reports
from spatial_analysis import analyze_crime_hotspots


PROJECT_ROOT = Path(__file__).resolve().parent


class CrimeHotspotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw_df = pd.DataFrame(
            [
                # Cluster A (HITEC City area - 12 dense points)
                *[
                    {
                        "id": i + 1,
                        "crime_type": "  theft " if i == 0 else "THEFT",
                        "description": "Cluster A incident",
                        "lat": 17.4435 + (i % 4) * 0.001,
                        "lng": 78.3772 + (i // 4) * 0.001,
                        "report_time": f"2026-03-{(i % 9) + 10} 18:15:00",
                    }
                    for i in range(12)
                ],
                # Cluster B (Charminar area - 12 dense points)
                *[
                    {
                        "id": 20 + i,
                        "crime_type": "ASSAULT",
                        "description": "Cluster B incident",
                        "lat": 17.3616 + (i % 4) * 0.001,
                        "lng": 78.4747 + (i // 4) * 0.001,
                        "report_time": f"2026-03-{(i % 9) + 10} 21:30:00",
                    }
                    for i in range(12)
                ],
                # Isolated spatial outlier (noise = -1)
                {
                    "id": 90,
                    "crime_type": "VANDALISM",
                    "description": "Isolated outlier",
                    "lat": 17.5200,
                    "lng": 78.5900,
                    "report_time": "2026-03-25 09:00:00",
                },
                # Dirty records to be removed by cleaning:
                {"id": 91, "crime_type": None, "description": "Missing type", "lat": 17.40, "lng": 78.45, "report_time": "2026-03-20 10:00:00"},
                {"id": 92, "crime_type": "ROBBERY", "description": "OOB coords", "lat": 0.0, "lng": 0.0, "report_time": "2026-03-20 10:00:00"},
                {"id": 93, "crime_type": "ROBBERY", "description": "Bad date", "lat": 17.40, "lng": 78.45, "report_time": "invalid-date"},
                # Exact duplicate of id 2
                {"id": 94, "crime_type": "THEFT", "description": "Duplicate", "lat": 17.4445, "lng": 78.3772, "report_time": "2026-03-11 18:15:00"},
            ]
        )

    def test_clean_crime_data_filters_invalid_rows_and_enriches_features(self) -> None:
        clean_df, report = clean_crime_data(self.raw_df)
        self.assertEqual(report["missing_crime_type_removed"], 1)
        self.assertEqual(report["invalid_or_oob_coords_removed"], 1)
        self.assertEqual(report["invalid_timestamps_removed"], 1)
        self.assertEqual(report["duplicate_rows_removed"], 1)
        self.assertEqual(len(clean_df), 25)
        self.assertEqual(clean_df["crime_type"].iloc[0], "THEFT")
        self.assertIn("zone_name", clean_df.columns)
        self.assertIn("hour_of_day", clean_df.columns)

    def test_original_telangana_dataset_cleans_cleanly(self) -> None:
        csv_path = PROJECT_ROOT / "telangana_dataset.csv"
        df = pd.read_csv(csv_path)
        clean_df, report = clean_crime_data(df)
        self.assertEqual(report["final_rows"], 150)
        self.assertGreaterEqual(len(clean_df), 150)

    def test_dbscan_kde_and_comparison_detect_clusters_and_noise(self) -> None:
        clean_df, _ = clean_crime_data(self.raw_df)
        out = analyze_crime_hotspots(clean_df, eps_km=1.0, min_samples=6, bandwidth_km=1.0)
        db_sum = out["dbscan"]["summary"]
        self.assertEqual(db_sum["n_clusters"], 2)
        self.assertEqual(db_sum["noise_incidents"], 1)
        self.assertIsNotNone(db_sum["silhouette_score"])
        self.assertGreater(db_sum["silhouette_score"], 0.8)

        kde_sum = out["kde"]["summary"]
        self.assertGreater(kde_sum["kde_hotspot_incidents"], 0)
        cmp_out = out["comparison"]
        self.assertEqual(cmp_out["total_incidents"], 25)
        self.assertGreater(len(cmp_out["comparison_guide"]), 0)

    def test_sqlite_operations_and_flask_endpoints_isolated(self) -> None:
        real_db = PROJECT_ROOT / "database.db"
        before_bytes = real_db.read_bytes() if real_db.exists() else None

        clean_df, _ = clean_crime_data(self.raw_df)
        scored_df = analyze_crime_hotspots(clean_df, eps_km=1.0, min_samples=6, bandwidth_km=1.0)["scored_df"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = Path(tmpdir) / "test_crime.db"
            inserted = replace_reports(scored_df, db_path=tmp_db)
            self.assertEqual(inserted, 25)

            theft_only = query_reports({"crime_type": "THEFT"}, db_path=tmp_db)
            self.assertEqual(len(theft_only), 12)

            trends = query_sql_trends(db_path=tmp_db)
            self.assertEqual(trends["total_reports"], 25)
            self.assertEqual(len(trends["by_hour"]), 24)

            client = create_app(db_path=tmp_db).test_client()
            with client.get("/") as home_resp:
                self.assertEqual(home_resp.status_code, 200)
            self.assertEqual(client.get("/api/health").get_json()["total_reports"], 25)

            nearby_resp = client.get("/api/reports/nearby?lat=17.4435&lng=78.3772&radius=1.0")
            self.assertEqual(nearby_resp.status_code, 200)
            self.assertEqual(len(nearby_resp.get_json()), 12)

            # Invalid coordinates rejected cleanly with 400
            bad_nearby = client.get("/api/reports/nearby?lat=0&lng=0&radius=1.0")
            self.assertEqual(bad_nearby.status_code, 400)

            bad_post = client.post("/api/reports", json={"crime_type": "THEFT", "lat": 0.0, "lng": 0.0})
            self.assertEqual(bad_post.status_code, 400)

            good_post = client.post(
                "/api/reports",
                json={"crime_type": "CYBERCRIME", "description": "Test pin", "lat": 17.4435, "lng": 78.3772},
            )
            self.assertEqual(good_post.status_code, 201)

            ana_resp = client.get("/api/analytics?eps_km=1.0&min_samples=6&bandwidth_km=1.0")
            self.assertEqual(ana_resp.status_code, 200)
            ana_json = ana_resp.get_json()
            self.assertEqual(ana_json["total_reports"], 26)
            self.assertEqual(ana_json["dbscan"]["summary"]["n_clusters"], 2)

            csv_resp = client.get("/api/export/reports.csv?crime_type=THEFT")
            self.assertEqual(csv_resp.status_code, 200)
            self.assertIn("text/csv", csv_resp.content_type)

        after_bytes = real_db.read_bytes() if real_db.exists() else None
        self.assertEqual(before_bytes, after_bytes)

    def test_synthetic_generator_reproducibility(self) -> None:
        df1 = generate_synthetic_crime_dataset(n_valid=100, seed=42)
        df2 = generate_synthetic_crime_dataset(n_valid=100, seed=42)
        self.assertEqual(len(df1), len(df2))
        self.assertTrue(df1.equals(df2))


if __name__ == "__main__":
    unittest.main()
