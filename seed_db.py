"""Rebuild database.db and static web exports cleanly via pipeline.py."""

from pipeline import run_pipeline


if __name__ == "__main__":
    summary = run_pipeline()
    print(
        f"Database seeded with {summary['cleaning_report']['final_rows']} cleaned crime records "
        f"({summary['dbscan']['n_clusters']} DBSCAN clusters)."
    )
