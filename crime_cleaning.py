"""Data cleaning, validation, zone enrichment, and reproducible benchmark
dataset generation for CrimeWatch Telangana.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import math
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd


# Telangana / Hyderabad bounding box for coordinate validation
TELANGANA_BOUNDS = {
    "lat_min": 15.80,
    "lat_max": 19.95,
    "lng_min": 77.20,
    "lng_max": 81.35,
}

HYDERABAD_ZONES: list[dict[str, Any]] = [
    {"zone_id": 1, "zone_name": "HITEC City & Madhapur", "lat": 17.4435, "lng": 78.3772, "district": "Rangareddy"},
    {"zone_id": 2, "zone_name": "Ameerpet & Panjagutta", "lat": 17.4375, "lng": 78.4482, "district": "Hyderabad"},
    {"zone_id": 3, "zone_name": "Secunderabad & Begumpet", "lat": 17.4399, "lng": 78.4983, "district": "Hyderabad"},
    {"zone_id": 4, "zone_name": "Charminar & Old City", "lat": 17.3616, "lng": 78.4747, "district": "Hyderabad"},
    {"zone_id": 5, "zone_name": "Banjara & Jubilee Hills", "lat": 17.4156, "lng": 78.4347, "district": "Hyderabad"},
    {"zone_id": 6, "zone_name": "Dilsukhnagar & LB Nagar", "lat": 17.3688, "lng": 78.5247, "district": "Rangareddy"},
    {"zone_id": 7, "zone_name": "Kukatpally & Miyapur", "lat": 17.4849, "lng": 78.4138, "district": "Medchal-Malkajgiri"},
    {"zone_id": 8, "zone_name": "Uppal & Tarnaka", "lat": 17.4058, "lng": 78.5591, "district": "Medchal-Malkajgiri"},
]

SEVERITY_MAP: dict[str, str] = {
    "MURDER": "Critical",
    "RAPE": "Critical",
    "KIDNAPPING": "Critical",
    "RIOTING": "High",
    "ASSAULT": "High",
    "ROBBERY": "High",
    "NARCOTICS (NDPS)": "High",
    "DRUG INCIDENT": "High",
    "BURGLARY": "Medium",
    "VEHICLE THEFT": "Medium",
    "THEFT": "Medium",
    "ROAD ACCIDENT": "Medium",
    "CYBERCRIME": "Medium",
    "CHEATING": "Medium",
    "VANDALISM": "Low",
    "PUBLIC DISTURBANCE": "Low",
    "SUSPICIOUS ACTIVITY": "Low",
    "NOISE COMPLAINT": "Low",
    "TRAFFIC VIOLATION": "Low",
    "MISSING PERSON": "Medium",
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    return r * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def assign_nearest_zone(lat: float, lng: float) -> tuple[int, str]:
    """Map a coordinate to the closest Hyderabad urban zone."""
    best_zone = HYDERABAD_ZONES[0]
    best_dist = float("inf")
    for z in HYDERABAD_ZONES:
        d = haversine_km(lat, lng, z["lat"], z["lng"])
        if d < best_dist:
            best_dist = d
            best_zone = z
    return int(best_zone["zone_id"]), str(best_zone["zone_name"])


def generate_synthetic_crime_dataset(
    output_path: str | Path | None = None,
    n_valid: int = 1050,
    seed: int = 42,
) -> pd.DataFrame:
    """Generate a reproducible synthetic Hyderabad crime dataset with spatial
    clusters, background noise, realistic time-of-day patterns, and intentional
    data-quality anomalies (~5%) for Pandas cleaning verification.
    """
    rng = np.random.default_rng(seed)

    # Zone profile: hotspot weight, spatial std (deg), preferred crime types, peak hour center
    zone_configs = [
        {"zone": HYDERABAD_ZONES[0], "weight": 0.18, "std": 0.008, "crimes": ["THEFT", "CYBERCRIME", "TRAFFIC VIOLATION", "VEHICLE THEFT"], "peak_hr": 19},
        {"zone": HYDERABAD_ZONES[1], "weight": 0.16, "std": 0.007, "crimes": ["THEFT", "CHEATING", "VEHICLE THEFT", "ROBBERY"], "peak_hr": 16},
        {"zone": HYDERABAD_ZONES[2], "weight": 0.14, "std": 0.008, "crimes": ["TRAFFIC VIOLATION", "PUBLIC DISTURBANCE", "ASSAULT", "ROBBERY"], "peak_hr": 18},
        {"zone": HYDERABAD_ZONES[3], "weight": 0.15, "std": 0.007, "crimes": ["ASSAULT", "PUBLIC DISTURBANCE", "VANDALISM", "THEFT"], "peak_hr": 21},
        {"zone": HYDERABAD_ZONES[4], "weight": 0.08, "std": 0.009, "crimes": ["SUSPICIOUS ACTIVITY", "NOISE COMPLAINT", "BURGLARY", "DRUG INCIDENT"], "peak_hr": 22},
        {"zone": HYDERABAD_ZONES[5], "weight": 0.12, "std": 0.008, "crimes": ["ROAD ACCIDENT", "THEFT", "VEHICLE THEFT", "BURGLARY"], "peak_hr": 18},
        {"zone": HYDERABAD_ZONES[6], "weight": 0.09, "std": 0.009, "crimes": ["BURGLARY", "ROAD ACCIDENT", "CHEATING", "THEFT"], "peak_hr": 20},
        {"zone": HYDERABAD_ZONES[7], "weight": 0.08, "std": 0.008, "crimes": ["ROAD ACCIDENT", "NOISE COMPLAINT", "VANDALISM", "SUSPICIOUS ACTIVITY"], "peak_hr": 17},
    ]
    zone_probs = np.array([cfg["weight"] for cfg in zone_configs])
    zone_probs = zone_probs / zone_probs.sum()

    descriptions = {
        "THEFT": ["Reported near commercial transit stop.", "Phone/wallet snatching reported by pedestrian.", "Market stall theft logged at beat station."],
        "VEHICLE THEFT": ["Two-wheeler missing from parking bay.", "Parked car break-in reported overnight."],
        "ASSAULT": ["Altercation reported near junction.", "Patrol unit responded to physical dispute."],
        "ROBBERY": ["Late-evening mugging reported near ATM.", "Chain snatching incident logged."],
        "BURGLARY": ["Residential lock tampering reported.", "Shop shutter forced open overnight."],
        "TRAFFIC VIOLATION": ["Signal jump & reckless driving citation.", "Wrong-way commuter violation logged."],
        "ROAD ACCIDENT": ["Two-vehicle collision at main intersection.", "Minor fender-bender reported during rush hour."],
        "VANDALISM": ["Property defacement reported by owner.", "Streetlight / signage damage logged."],
        "PUBLIC DISTURBANCE": ["Crowd disturbance dispersed by patrol.", "Late-night street commotion reported."],
        "NOISE COMPLAINT": ["Loud event complaint filed by residents.", "After-hours noise complaint logged."],
        "SUSPICIOUS ACTIVITY": ["Unattended package / loitering reported.", "Resident flagged suspicious vehicle."],
        "DRUG INCIDENT": ["Suspected NDPS possession patrol check.", "Substance incident logged near transit hub."],
        "CYBERCRIME": ["UPI / phishing fraud complaint logged.", "Online impersonation scam reported."],
        "CHEATING": ["Payment/invoice fraud report filed.", "Rental deposit fraud complaint logged."],
    }

    end_dt = datetime(2026, 4, 15, 23, 0, 0)
    rows: list[dict[str, Any]] = []
    n_clustered = int(n_valid * 0.88)
    n_noise = n_valid - n_clustered

    for idx in range(n_clustered):
        cfg = zone_configs[int(rng.choice(len(zone_configs), p=zone_probs))]
        z = cfg["zone"]
        lat = float(z["lat"] + rng.normal(0.0, cfg["std"]))
        lng = float(z["lng"] + rng.normal(0.0, cfg["std"]))
        ctype = str(rng.choice(cfg["crimes"]))
        # Realistic slight casing/whitespace variations for cleaning to normalize
        if idx % 17 == 0:
            ctype = f"  {ctype.lower()}  "

        days_ago = int(rng.integers(0, 90))
        hour = int(round(rng.normal(cfg["peak_hr"], 3.5))) % 24
        minute = int(rng.integers(0, 60))
        second = int(rng.integers(0, 60))
        ts = (end_dt - timedelta(days=days_ago)).replace(hour=hour, minute=minute, second=second)

        desc_choices = descriptions.get(ctype.strip().upper(), ["Incident logged at local station."])
        rows.append(
            {
                "id": 1000 + idx,
                "crime_type": ctype,
                "description": str(rng.choice(desc_choices)),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "report_time": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "Synthetic Benchmark",
            }
        )

    # ~12% scattered city-wide noise incidents (tests DBSCAN noise filtering vs KDE smoothing)
    all_crimes = list(descriptions.keys())
    for j in range(n_noise):
        ctype = str(rng.choice(all_crimes))
        lat = float(rng.uniform(17.31, 17.52))
        lng = float(rng.uniform(78.34, 78.59))
        days_ago = int(rng.integers(0, 90))
        ts = (end_dt - timedelta(days=days_ago)).replace(
            hour=int(rng.integers(0, 24)),
            minute=int(rng.integers(0, 60)),
            second=int(rng.integers(0, 60)),
        )
        rows.append(
            {
                "id": 1000 + n_clustered + j,
                "crime_type": ctype,
                "description": str(rng.choice(descriptions[ctype])),
                "lat": round(lat, 6),
                "lng": round(lng, 6),
                "report_time": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "Synthetic Benchmark",
            }
        )

    # Intentional dirty records to verify cleaning pipeline:
    dirty_rows = [
        # Exact duplicates (18 rows)
        *rows[:18],
        # Missing crime_type (8 rows)
        *[
            {"id": 9000 + k, "crime_type": None, "description": "Missing category", "lat": 17.41, "lng": 78.47, "report_time": "2026-03-20 12:00:00", "source": "Synthetic Benchmark"}
            for k in range(8)
        ],
        # Out-of-bounds / invalid coordinates (10 rows)
        *[
            {"id": 9100 + k, "crime_type": "THEFT", "description": "Invalid GPS", "lat": 0.0 if k % 2 == 0 else 42.5, "lng": 0.0 if k % 2 == 0 else -75.0, "report_time": "2026-03-21 15:00:00", "source": "Synthetic Benchmark"}
            for k in range(10)
        ],
        # Invalid timestamps (6 rows)
        *[
            {"id": 9200 + k, "crime_type": "VANDALISM", "description": "Bad timestamp", "lat": 17.43, "lng": 78.44, "report_time": "not-a-date", "source": "Synthetic Benchmark"}
            for k in range(6)
        ],
    ]

    full_df = pd.DataFrame(rows + dirty_rows).sample(frac=1.0, random_state=seed).reset_index(drop=True)
    if output_path is not None:
        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        full_df.to_csv(out_path, index=False)
    return full_df


def clean_crime_data(raw_df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Clean and validate crime incident DataFrame with Pandas.

    Steps:
    1. Validate required schema columns (crime_type, lat, lng, report_time).
    2. Normalize crime_type casing/whitespace and strip descriptions.
    3. Remove rows with missing/blank crime_type.
    4. Coerce lat/lng to numeric and filter outside Telangana bounding box.
    5. Parse report_time timestamps and drop invalid dates.
    6. Remove duplicate incidents (same crime_type, rounded coords, report_time).
    7. Enrich with severity tier, temporal features, and nearest Hyderabad zone.
    """
    required_cols = {"crime_type", "lat", "lng", "report_time"}
    missing_cols = required_cols - set(raw_df.columns)
    if missing_cols:
        raise ValueError(f"Missing required columns: {sorted(missing_cols)}")

    df = raw_df.copy()
    initial_rows = int(len(df))

    # Normalize & remove missing crime_type
    df["crime_type"] = df["crime_type"].where(df["crime_type"].notna(), np.nan)
    missing_type_mask = df["crime_type"].isna() | (
        df["crime_type"].astype(str).str.strip().isin(["", "nan", "None", "NULL", "null"])
    )
    missing_crime_type_removed = int(missing_type_mask.sum())
    df = df.loc[~missing_type_mask].copy()
    df["crime_type"] = df["crime_type"].astype(str).str.strip().str.upper()

    if "description" in df.columns:
        df["description"] = (
            df["description"]
            .fillna("No description provided.")
            .astype(str)
            .str.strip()
            .replace({"": "No description provided.", "nan": "No description provided."})
        )
    else:
        df["description"] = "No description provided."

    if "source" not in df.columns:
        df["source"] = "Uploaded / Seeded"
    else:
        df["source"] = df["source"].fillna("Uploaded / Seeded").astype(str).str.strip()

    # Numeric coordinate validation & Telangana bounding box filter
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lng"] = pd.to_numeric(df["lng"], errors="coerce")
    nan_coord_mask = df[["lat", "lng"]].isna().any(axis=1)
    oob_coord_mask = (
        ~nan_coord_mask
        & (
            (df["lat"] < TELANGANA_BOUNDS["lat_min"])
            | (df["lat"] > TELANGANA_BOUNDS["lat_max"])
            | (df["lng"] < TELANGANA_BOUNDS["lng_min"])
            | (df["lng"] > TELANGANA_BOUNDS["lng_max"])
        )
    )
    invalid_coords_removed = int((nan_coord_mask | oob_coord_mask).sum())
    df = df.loc[~(nan_coord_mask | oob_coord_mask)].copy()

    # Timestamp parsing
    df["report_dt"] = pd.to_datetime(df["report_time"], errors="coerce")
    invalid_timestamps_removed = int(df["report_dt"].isna().sum())
    df = df.dropna(subset=["report_dt"]).copy()
    df["report_time"] = df["report_dt"].dt.strftime("%Y-%m-%d %H:%M:%S")

    # Deduplicate on normalized spatial-temporal signature
    df["_lat_round"] = df["lat"].round(5)
    df["_lng_round"] = df["lng"].round(5)
    dup_mask = df.duplicated(subset=["crime_type", "_lat_round", "_lng_round", "report_time"])
    duplicate_rows_removed = int(dup_mask.sum())
    df = df.loc[~dup_mask].drop(columns=["_lat_round", "_lng_round"]).copy()

    df = df.sort_values("report_dt").reset_index(drop=True)
    if "id" not in df.columns or df["id"].isna().any() or df["id"].duplicated().any():
        df["id"] = np.arange(1, len(df) + 1)
    else:
        df["id"] = pd.to_numeric(df["id"], errors="coerce").fillna(0).astype(int)

    # Feature enrichment (zone, severity, temporal features)
    zones = df.apply(lambda r: assign_nearest_zone(float(r["lat"]), float(r["lng"])), axis=1)
    df["zone_id"] = [z[0] for z in zones]
    df["zone_name"] = [z[1] for z in zones]
    df["severity"] = df["crime_type"].map(lambda c: SEVERITY_MAP.get(c, "Medium"))
    df["report_date"] = df["report_dt"].dt.strftime("%Y-%m-%d")
    df["hour_of_day"] = df["report_dt"].dt.hour.astype(int)
    df["day_of_week"] = df["report_dt"].dt.day_name()
    df["is_weekend"] = df["report_dt"].dt.dayofweek.isin([5, 6]).astype(int)
    df = df.drop(columns=["report_dt"])

    final_rows = int(len(df))
    report = {
        "initial_rows": initial_rows,
        "final_rows": final_rows,
        "rows_removed": initial_rows - final_rows,
        "retention_rate_pct": round((final_rows / initial_rows) * 100, 2) if initial_rows else 0.0,
        "missing_crime_type_removed": missing_crime_type_removed,
        "invalid_or_oob_coords_removed": invalid_coords_removed,
        "invalid_timestamps_removed": invalid_timestamps_removed,
        "duplicate_rows_removed": duplicate_rows_removed,
        "unique_crime_types": int(df["crime_type"].nunique()) if final_rows else 0,
        "unique_zones": int(df["zone_name"].nunique()) if final_rows else 0,
        "date_range": {
            "start": str(df["report_date"].min()) if final_rows else None,
            "end": str(df["report_date"].max()) if final_rows else None,
        },
    }
    return df, report
