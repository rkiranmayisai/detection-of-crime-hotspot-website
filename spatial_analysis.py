"""Spatial hotspot analytics: Haversine DBSCAN clustering, Kernel Density
Estimation (KDE), temporal/zone trends, and quantitative DBSCAN vs. KDE comparison.
"""

from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN
from sklearn.metrics import silhouette_score
from sklearn.neighbors import KernelDensity

from crime_cleaning import haversine_km


EARTH_RADIUS_KM = 6371.0088


def _coords_radians(df: pd.DataFrame) -> np.ndarray:
    return np.radians(df[["lat", "lng"]].to_numpy(dtype=float))


def run_dbscan_clustering(
    df: pd.DataFrame,
    eps_km: float = 1.1,
    min_samples: int = 12,
) -> dict[str, Any]:
    """Run Haversine DBSCAN clustering on crime coordinates."""
    if df.empty:
        raise ValueError("Cannot run DBSCAN on an empty dataset.")

    coords_rad = _coords_radians(df)
    eps_rad = float(eps_km) / EARTH_RADIUS_KM
    model = DBSCAN(
        eps=eps_rad,
        min_samples=int(min_samples),
        metric="haversine",
        algorithm="ball_tree",
    )
    labels = model.fit_predict(coords_rad)

    out_df = df.copy()
    out_df["dbscan_cluster"] = labels.astype(int)
    out_df["is_dbscan_hotspot"] = (out_df["dbscan_cluster"] != -1).astype(int)

    unique_clusters = sorted(int(c) for c in set(labels) if c != -1)
    n_clusters = len(unique_clusters)
    n_total = len(out_df)
    n_noise = int((labels == -1).sum())
    noise_pct = round((n_noise / n_total) * 100, 2) if n_total else 0.0

    # Silhouette score on clustered (non-noise) incidents using Haversine distances
    non_noise_mask = labels != -1
    sil_score: float | None = None
    if n_clusters >= 2 and int(non_noise_mask.sum()) > n_clusters:
        sil_score = round(
            float(
                silhouette_score(
                    coords_rad[non_noise_mask],
                    labels[non_noise_mask],
                    metric="haversine",
                )
            ),
            4,
        )

    # Summarize discovered clusters
    cluster_summaries: list[dict[str, Any]] = []
    for cid in unique_clusters:
        grp = out_df[out_df["dbscan_cluster"] == cid]
        c_lat = float(grp["lat"].mean())
        c_lng = float(grp["lng"].mean())
        max_radius = max(
            haversine_km(c_lat, c_lng, float(r["lat"]), float(r["lng"]))
            for _, r in grp.iterrows()
        )
        zone_mode = grp["zone_name"].mode()
        top_crime = grp["crime_type"].mode()
        peak_hr = grp["hour_of_day"].mode() if "hour_of_day" in grp.columns else pd.Series([0])
        cluster_summaries.append(
            {
                "cluster_id": int(cid),
                "zone_label": str(zone_mode.iloc[0]) if len(zone_mode) else f"Cluster {cid}",
                "incident_count": int(len(grp)),
                "share_pct": round((len(grp) / n_total) * 100, 2),
                "centroid_lat": round(c_lat, 6),
                "centroid_lng": round(c_lng, 6),
                "radius_km": round(max_radius, 3),
                "top_crime_type": str(top_crime.iloc[0]) if len(top_crime) else "N/A",
                "peak_hour": int(peak_hr.iloc[0]) if len(peak_hr) else 0,
            }
        )
    cluster_summaries.sort(key=lambda r: r["incident_count"], reverse=True)

    # Sensitivity sweep over eps_km for tuning documentation
    sensitivity: list[dict[str, Any]] = []
    for candidate_eps in [0.6, 0.8, 1.0, 1.1, 1.3, 1.6]:
        sweep_labels = DBSCAN(
            eps=candidate_eps / EARTH_RADIUS_KM,
            min_samples=int(min_samples),
            metric="haversine",
            algorithm="ball_tree",
        ).fit_predict(coords_rad)
        sweep_clusters = len([c for c in set(sweep_labels) if c != -1])
        sweep_noise_pct = round(float((sweep_labels == -1).mean() * 100), 2)
        sweep_mask = sweep_labels != -1
        sweep_sil = None
        if sweep_clusters >= 2 and int(sweep_mask.sum()) > sweep_clusters:
            sweep_sil = round(
                float(
                    silhouette_score(
                        coords_rad[sweep_mask],
                        sweep_labels[sweep_mask],
                        metric="haversine",
                    )
                ),
                4,
            )
        sensitivity.append(
            {
                "eps_km": candidate_eps,
                "min_samples": int(min_samples),
                "clusters": int(sweep_clusters),
                "noise_pct": sweep_noise_pct,
                "silhouette_score": sweep_sil,
            }
        )

    return {
        "df": out_df,
        "summary": {
            "eps_km": float(eps_km),
            "min_samples": int(min_samples),
            "n_clusters": int(n_clusters),
            "clustered_incidents": int(n_total - n_noise),
            "noise_incidents": int(n_noise),
            "noise_pct": noise_pct,
            "clustered_pct": round(100.0 - noise_pct, 2),
            "silhouette_score": sil_score,
        },
        "clusters": cluster_summaries,
        "sensitivity": sensitivity,
    }


def run_kde_hotspots(
    df: pd.DataFrame,
    bandwidth_km: float = 1.2,
    grid_size: int = 36,
    hotspot_quantile: float = 0.40,
) -> dict[str, Any]:
    """Estimate smooth spatial crime density using Haversine Gaussian KDE."""
    if df.empty:
        raise ValueError("Cannot run KDE on an empty dataset.")

    coords_rad = _coords_radians(df)
    bw_rad = max(0.05, float(bandwidth_km)) / EARTH_RADIUS_KM
    kde = KernelDensity(bandwidth=bw_rad, metric="haversine", kernel="gaussian")
    kde.fit(coords_rad)

    # Point density for each crime report
    point_densities = np.exp(kde.score_samples(coords_rad))
    p_min, p_max = float(point_densities.min()), float(point_densities.max())
    if p_max > p_min:
        point_norm = (point_densities - p_min) / (p_max - p_min)
    else:
        point_norm = np.ones_like(point_densities)

    out_df = df.copy()
    out_df["kde_density"] = np.round(point_norm, 4)

    point_threshold = float(np.quantile(point_norm, hotspot_quantile))
    out_df["is_kde_hotspot"] = (out_df["kde_density"] >= point_threshold).astype(int)

    # Spatial grid evaluation for heatmap contour & Power BI export
    lat_pad = max(0.015, (float(df["lat"].max()) - float(df["lat"].min())) * 0.08)
    lng_pad = max(0.015, (float(df["lng"].max()) - float(df["lng"].min())) * 0.08)
    lat_lin = np.linspace(float(df["lat"].min()) - lat_pad, float(df["lat"].max()) + lat_pad, grid_size)
    lng_lin = np.linspace(float(df["lng"].min()) - lng_pad, float(df["lng"].max()) + lng_pad, grid_size)
    grid_lat, grid_lng = np.meshgrid(lat_lin, lng_lin)
    grid_coords_deg = np.column_stack([grid_lat.ravel(), grid_lng.ravel()])
    grid_densities = np.exp(kde.score_samples(np.radians(grid_coords_deg)))

    g_min, g_max = float(grid_densities.min()), float(grid_densities.max())
    grid_norm = (grid_densities - g_min) / (g_max - g_min) if g_max > g_min else np.ones_like(grid_densities)
    grid_thresh = float(np.quantile(grid_norm, 0.85))

    grid_cells: list[dict[str, Any]] = []
    for idx, (lat_v, lng_v) in enumerate(grid_coords_deg):
        intensity = float(grid_norm[idx])
        if intensity < 0.05:
            continue
        if intensity >= 0.75:
            tier = "Critical Hotspot"
        elif intensity >= grid_thresh:
            tier = "High Hotspot"
        elif intensity >= 0.30:
            tier = "Moderate"
        else:
            tier = "Low"
        grid_cells.append(
            {
                "cell_id": idx + 1,
                "lat": round(float(lat_v), 6),
                "lng": round(float(lng_v), 6),
                "raw_density": round(float(grid_densities[idx]), 4),
                "intensity": round(intensity, 4),
                "is_hotspot": int(intensity >= grid_thresh),
                "risk_tier": tier,
            }
        )
    grid_cells.sort(key=lambda c: c["intensity"], reverse=True)

    return {
        "df": out_df,
        "summary": {
            "bandwidth_km": float(bandwidth_km),
            "grid_size": int(grid_size),
            "hotspot_quantile": float(hotspot_quantile),
            "point_hotspot_threshold": round(point_threshold, 4),
            "peak_raw_density": round(p_max, 4),
            "kde_hotspot_incidents": int(out_df["is_kde_hotspot"].sum()),
            "kde_hotspot_pct": round(float(out_df["is_kde_hotspot"].mean() * 100), 2),
        },
        "grid_cells": grid_cells,
        "top_hotspots": grid_cells[:15],
    }


def compare_dbscan_and_kde(df_scored: pd.DataFrame) -> dict[str, Any]:
    """Quantify spatial agreement and explain practical differences between
    DBSCAN clustering and KDE hotspot estimation.
    """
    db_hot = df_scored["is_dbscan_hotspot"].astype(int) == 1
    kde_hot = df_scored["is_kde_hotspot"].astype(int) == 1

    both = int((db_hot & kde_hot).sum())
    db_only = int((db_hot & ~kde_hot).sum())
    kde_only = int((~db_hot & kde_hot).sum())
    neither = int((~db_hot & ~kde_hot).sum())
    total = int(len(df_scored))

    union = both + db_only + kde_only
    agreement_pct = round(((both + neither) / total) * 100, 2) if total else 0.0
    jaccard_pct = round((both / union) * 100, 2) if union else 0.0

    return {
        "total_incidents": total,
        "both_hotspot": both,
        "dbscan_only": db_only,
        "kde_only": kde_only,
        "neither": neither,
        "agreement_pct": agreement_pct,
        "jaccard_overlap_pct": jaccard_pct,
        "comparison_guide": [
            {
                "aspect": "Output Structure",
                "dbscan": "Discrete cluster IDs (0, 1, 2...) plus explicit outlier/noise label (-1).",
                "kde": "Continuous probability/intensity surface across the entire city grid.",
            },
            {
                "aspect": "Noise Handling",
                "dbscan": "Explicitly filters isolated scatter points as noise (-1) so random reports don't form fake zones.",
                "kde": "Smooths isolated points into low-intensity tails rather than discarding them.",
            },
            {
                "aspect": "Key Tuning Parameters",
                "dbscan": "eps_km (neighborhood radius) & min_samples (minimum density to form a core zone).",
                "kde": "bandwidth_km (smoothing kernel width) & contour percentile threshold.",
            },
            {
                "aspect": "When It Is Most Useful",
                "dbscan": "Best for assigning patrol beats, counting distinct hotspot pockets, and isolating anomalous scatter.",
                "kde": "Best for continuous heatmaps, identifying gradual risk corridors between hubs, and citizen risk lookup.",
            },
        ],
    }


def analyze_crime_hotspots(
    df: pd.DataFrame,
    eps_km: float = 1.1,
    min_samples: int = 12,
    bandwidth_km: float = 1.2,
) -> dict[str, Any]:
    """Run full DBSCAN + KDE spatial analysis and comparison on cleaned reports."""
    db_out = run_dbscan_clustering(df, eps_km=eps_km, min_samples=min_samples)
    kde_out = run_kde_hotspots(db_out["df"], bandwidth_km=bandwidth_km)
    scored_df = kde_out["df"]
    comparison = compare_dbscan_and_kde(scored_df)

    return {
        "scored_df": scored_df,
        "dbscan": {
            "summary": db_out["summary"],
            "clusters": db_out["clusters"],
            "sensitivity": db_out["sensitivity"],
        },
        "kde": {
            "summary": kde_out["summary"],
            "grid_cells": kde_out["grid_cells"],
            "top_hotspots": kde_out["top_hotspots"],
        },
        "comparison": comparison,
    }
