"""End-to-end Data Engineering & Spatial Analytics batch pipeline for
CrimeWatch Telangana:
1. Generate/load raw crime reports CSV (with reproducible dirty anomalies).
2. Clean & validate coordinates, timestamps, duplicates, and zone mapping (Pandas).
3. Run Haversine DBSCAN clustering & Kernel Density Estimation (KDE) + comparison.
4. Persist normalized tables and run logs into SQLite (database.db).
5. Export Power BI star-schema CSVs, static GitHub Pages JSON/JS, and figures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

from crime_cleaning import (
    HYDERABAD_ZONES,
    clean_crime_data,
    generate_synthetic_crime_dataset,
)
from db_manager import log_hotspot_run, query_sql_trends, replace_reports
from spatial_analysis import analyze_crime_hotspots


PROJECT_ROOT = Path(__file__).resolve().parent


def _generate_figures(
    scored_df: pd.DataFrame,
    spatial_out: dict[str, Any],
    trends: dict[str, Any],
    figures_dir: Path,
) -> list[Path]:
    figures_dir.mkdir(parents=True, exist_ok=True)
    sns.set_theme(style="darkgrid")
    saved: list[Path] = []

    # 1. Side-by-side DBSCAN vs KDE spatial comparison
    fig, axes = plt.subplots(1, 2, figsize=(14, 6), sharex=True, sharey=True)

    noise_df = scored_df[scored_df["dbscan_cluster"] == -1]
    clustered_df = scored_df[scored_df["dbscan_cluster"] != -1]
    axes[0].scatter(noise_df["lng"], noise_df["lat"], c="#94a3b8", s=18, alpha=0.5, label="Noise (-1)")
    if not clustered_df.empty:
        scatter0 = axes[0].scatter(
            clustered_df["lng"],
            clustered_df["lat"],
            c=clustered_df["dbscan_cluster"],
            cmap="tab10",
            s=28,
            alpha=0.85,
            label="DBSCAN Clusters",
        )
        for c in spatial_out["dbscan"]["clusters"]:
            axes[0].annotate(
                f"#{c['cluster_id']}",
                (c["centroid_lng"], c["centroid_lat"]),
                fontsize=9,
                fontweight="bold",
                ha="center",
                bbox={"boxstyle": "round,pad=0.2", "facecolor": "white", "alpha": 0.75},
            )
    axes[0].set_title(
        f"DBSCAN Clustering (clusters={spatial_out['dbscan']['summary']['n_clusters']}, "
        f"noise={spatial_out['dbscan']['summary']['noise_pct']}%)"
    )
    axes[0].set_xlabel("Longitude")
    axes[0].set_ylabel("Latitude")
    axes[0].legend(loc="lower left")

    grid_df = pd.DataFrame(spatial_out["kde"]["grid_cells"])
    if not grid_df.empty:
        sc1 = axes[1].scatter(
            grid_df["lng"],
            grid_df["lat"],
            c=grid_df["intensity"],
            cmap="inferno",
            s=45,
            alpha=0.7,
            marker="s",
        )
        fig.colorbar(sc1, ax=axes[1], label="Normalized KDE Intensity")
    axes[1].scatter(scored_df["lng"], scored_df["lat"], c="cyan", s=8, alpha=0.35)
    axes[1].set_title(
        f"KDE Density Surface (bw={spatial_out['kde']['summary']['bandwidth_km']}km, "
        f"agree={spatial_out['comparison']['agreement_pct']}%)"
    )
    axes[1].set_xlabel("Longitude")

    fig.suptitle("DBSCAN vs. Kernel Density Estimation (KDE) — Hyderabad Spatial Hotspots", fontsize=13, fontweight="bold")
    fig.tight_layout()
    p1 = figures_dir / "01_dbscan_vs_kde_comparison.png"
    fig.savefig(p1, dpi=150)
    plt.close(fig)
    saved.append(p1)

    # 2. Temporal crime trends (hourly + weekday)
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))
    hr_df = pd.DataFrame(trends["by_hour"])
    axes[0].plot(hr_df["hour"], hr_df["count"], marker="o", color="#4f46e5", linewidth=2)
    axes[0].fill_between(hr_df["hour"], hr_df["count"], color="#6366f1", alpha=0.2)
    axes[0].set_title("Incidents by Hour of Day")
    axes[0].set_xlabel("Hour (0–23)")
    axes[0].set_ylabel("Incident Count")
    axes[0].set_xticks(range(0, 24, 3))

    wd_df = pd.DataFrame(trends["by_weekday"])
    sns.barplot(data=wd_df, x="day_of_week", y="count", ax=axes[1], color="#10b981")
    axes[1].set_title("Incidents by Day of Week")
    axes[1].set_xlabel("")
    axes[1].set_ylabel("Incident Count")
    axes[1].tick_params(axis="x", rotation=25)

    fig.tight_layout()
    p2 = figures_dir / "02_temporal_crime_trends.png"
    fig.savefig(p2, dpi=150)
    plt.close(fig)
    saved.append(p2)

    # 3. Zone & crime category breakdown
    fig, axes = plt.subplots(1, 2, figsize=(14, 5.5))
    zone_df = pd.DataFrame(trends["by_zone"]).head(8)
    sns.barplot(data=zone_df, y="zone_name", x="count", ax=axes[0], color="#f59e0b")
    axes[0].set_title("Crimes by Hyderabad Zone")
    axes[0].set_xlabel("Incident Count")
    axes[0].set_ylabel("")

    type_df = pd.DataFrame(trends["by_crime_type"]).head(10)
    sns.barplot(data=type_df, y="crime_type", x="count", ax=axes[1], color="#ef4444")
    axes[1].set_title("Top Crime Categories")
    axes[1].set_xlabel("Incident Count")
    axes[1].set_ylabel("")

    fig.tight_layout()
    p3 = figures_dir / "03_zone_and_type_breakdown.png"
    fig.savefig(p3, dpi=150)
    plt.close(fig)
    saved.append(p3)

    return saved


def run_pipeline(
    project_root: str | Path | None = None,
    raw_csv_path: str | Path | None = None,
    eps_km: float = 1.1,
    min_samples: int = 12,
    bandwidth_km: float = 1.2,
) -> dict[str, Any]:
    """Execute cleaning, spatial clustering/KDE, SQLite persistence, Power BI
    exports, static web artifacts, and analytical figures.
    """
    root = Path(project_root) if project_root is not None else PROJECT_ROOT
    raw_path = Path(raw_csv_path) if raw_csv_path is not None else root / "hyderabad_crime_raw.csv"
    db_path = root / "database.db"

    if not raw_path.exists():
        generate_synthetic_crime_dataset(raw_path, n_valid=1050, seed=42)

    raw_df = pd.read_csv(raw_path)
    clean_df, cleaning_report = clean_crime_data(raw_df)
    spatial_out = analyze_crime_hotspots(
        clean_df,
        eps_km=eps_km,
        min_samples=min_samples,
        bandwidth_km=bandwidth_km,
    )
    scored_df: pd.DataFrame = spatial_out["scored_df"]

    # Persist into SQLite and compute SQL trend aggregations
    replace_reports(scored_df, db_path=db_path)
    log_hotspot_run(
        {
            "total_records": len(scored_df),
            "dbscan_eps_km": eps_km,
            "dbscan_min_samples": min_samples,
            "dbscan_clusters": spatial_out["dbscan"]["summary"]["n_clusters"],
            "dbscan_noise_pct": spatial_out["dbscan"]["summary"]["noise_pct"],
            "dbscan_silhouette": spatial_out["dbscan"]["summary"]["silhouette_score"],
            "kde_bandwidth_km": bandwidth_km,
            "kde_peak_density": spatial_out["kde"]["summary"]["peak_raw_density"],
            "method_overlap_pct": spatial_out["comparison"]["agreement_pct"],
        },
        db_path=db_path,
    )
    trends = query_sql_trends(db_path=db_path)

    # Power BI star-schema exports
    exports_dir = root / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    scored_df.to_csv(exports_dir / "fact_crime_reports.csv", index=False)
    pd.DataFrame(spatial_out["dbscan"]["clusters"]).to_csv(
        exports_dir / "dim_dbscan_clusters.csv", index=False
    )
    pd.DataFrame(spatial_out["kde"]["grid_cells"]).to_csv(
        exports_dir / "dim_kde_hotspots.csv", index=False
    )
    zone_dim_df = pd.DataFrame(HYDERABAD_ZONES).merge(
        pd.DataFrame(trends["by_zone"]), on="zone_name", how="left"
    ).fillna(0)
    zone_dim_df.to_csv(exports_dir / "dim_zones.csv", index=False)

    # Reports & static GitHub Pages payload
    (root / "cleaning_report.json").write_text(
        json.dumps(cleaning_report, indent=2), encoding="utf-8"
    )
    static_payload = {
        "total_reports": len(scored_df),
        "cleaning": cleaning_report,
        "trends": trends,
        "dbscan": spatial_out["dbscan"],
        "kde": {
            "summary": spatial_out["kde"]["summary"],
            "top_hotspots": spatial_out["kde"]["top_hotspots"],
        },
        "comparison": spatial_out["comparison"],
    }
    (root / "static_analytics.json").write_text(
        json.dumps(static_payload, indent=2), encoding="utf-8"
    )

    static_records = scored_df[
        [
            "id",
            "crime_type",
            "severity",
            "description",
            "lat",
            "lng",
            "zone_name",
            "report_time",
            "report_date",
            "hour_of_day",
            "day_of_week",
            "dbscan_cluster",
            "is_dbscan_hotspot",
            "kde_density",
        ]
    ].to_dict(orient="records")
    (root / "crime_data.js").write_text(
        "const CRIME_DATA = " + json.dumps(static_records, indent=2) + ";\n",
        encoding="utf-8",
    )

    figures = _generate_figures(scored_df, spatial_out, trends, root / "figures")
    return {
        "cleaning_report": cleaning_report,
        "dbscan": spatial_out["dbscan"]["summary"],
        "kde": spatial_out["kde"]["summary"],
        "comparison": spatial_out["comparison"],
        "trends": trends,
        "figures": [str(p) for p in figures],
    }


if __name__ == "__main__":
    summary = run_pipeline()
    print("Crime hotspot pipeline completed!")
    print(f"Cleaned rows: {summary['cleaning_report']['final_rows']} / {summary['cleaning_report']['initial_rows']}")
    print("DBSCAN:", summary["dbscan"])
    print("KDE:", summary["kde"])
    print(
        f"Comparison: agreement={summary['comparison']['agreement_pct']}%, "
        f"jaccard={summary['comparison']['jaccard_overlap_pct']}%"
    )
