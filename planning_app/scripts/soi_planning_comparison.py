"""Compare a copied SOI VA05 worksheet with a saved Planning extract."""

import argparse
import csv
import hashlib
import sqlite3
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from app.forecasting.weekly_intake import financial_year, financial_year_start
from scripts.soi_report_review import (
    EXCEPTION_FIELDS,
    _csv_content,
    build_outputs,
    read_source,
    write_outputs,
)
from scripts.weekly_intake_review import verified_weekly_rows


COMPARISON_FIELDS = (
    "source_file", "source_sha256", "source_exception_rows",
    "extract", "captured_at_utc", "extract_sha256", "capture_rules", "analysis_rules",
    "financial_year", "financial_week", "week_start", "week_end",
    "source_nonvoid_releases", "source_nonvoid_gbp",
    "source_unknown_void_releases", "source_unknown_void_gbp",
    "planning_coverage", "planning_nonvoid_releases", "planning_exceptions",
    "planning_nonvoid_gbp", "source_minus_planning_gbp",
)


def compare(input_path: Path, database: Path, extract_id: int, output_dir: Path) -> list[dict[str, str]]:
    source_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
    data, exceptions, _ = read_source(input_path)
    if hashlib.sha256(input_path.read_bytes()).hexdigest() != source_hash:
        raise ValueError("The SOI CSV changed while it was being read; retry the comparison.")
    profiles, _ = build_outputs(data, input_path.name)
    source_weeks = [
        row for row in profiles
        if row["period_kind"] == "week" and int(row["intake_rows"]) > 0
    ]
    if not source_weeks:
        raise ValueError(
            f"No usable main rows in the SOI CSV ({len(exceptions)} source rows excluded). "
            "Run the SOI report review to inspect its exceptions."
        )

    planning_rows, planning_weeks, _ = verified_weekly_rows(database, extract_id, history=True)
    planning_by_week = {
        (financial_year(week.start), week.number): row
        for row, week in zip(planning_rows, planning_weeks)
    }
    extract = planning_rows[0]
    comparison = []
    for source in source_weeks:
        year, week_number = int(source["financial_year"]), int(source["period"])
        start = financial_year_start(year) + timedelta(weeks=week_number - 1)
        planning = planning_by_week.get((year, week_number))
        value = planning["net_gbp"] if planning else ""
        difference = (
            format(Decimal(source["va05_gbp_nonvoid"]) - Decimal(value), "f")
            if value else ""
        )
        comparison.append({
            "source_file": input_path.name,
            "source_sha256": source_hash,
            "source_exception_rows": str(len(exceptions)),
            "extract": extract["extract"],
            "captured_at_utc": extract["captured_at_utc"],
            "extract_sha256": extract["extract_sha256"],
            "capture_rules": extract["capture_rules"],
            "analysis_rules": extract["analysis_rules"],
            "financial_year": source["financial_year"],
            "financial_week": source["period"],
            "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
            "source_nonvoid_releases": source["releases_nonvoid"],
            "source_nonvoid_gbp": source["va05_gbp_nonvoid"],
            "source_unknown_void_releases": source["releases_void_unknown"],
            "source_unknown_void_gbp": source["va05_gbp_void_unknown"],
            "planning_coverage": planning["coverage"] if planning else "unavailable_or_partial",
            "planning_nonvoid_releases": planning["included_releases"] if planning else "",
            "planning_exceptions": planning["exceptions"] if planning else "",
            "planning_nonvoid_gbp": value,
            "source_minus_planning_gbp": difference,
        })

    write_outputs(output_dir, {
        "weekly-comparison.csv": _csv_content(COMPARISON_FIELDS, comparison),
        "source-exceptions.csv": _csv_content(EXCEPTION_FIELDS, exceptions),
    })
    return comparison


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Copied SOI worksheet CSV")
    parser.add_argument("--db", type=Path, required=True, help="Local SQLite database (read-only)")
    parser.add_argument("--extract-id", type=int, required=True, help="Saved Planning extract ID")
    parser.add_argument("--output-dir", type=Path, required=True, help="Directory for comparison CSVs")
    args = parser.parse_args()
    try:
        rows = compare(args.input, args.db, args.extract_id, args.output_dir)
    except (OSError, sqlite3.Error, csv.Error, UnicodeError, ValueError) as exc:
        parser.exit(1, f"SOI Planning comparison failed: {exc}\n")
    unavailable = sum(row["planning_coverage"] != "observed" for row in rows)
    unknown_void = sum(int(row["source_unknown_void_releases"]) for row in rows)
    print(f"Weekly comparison: {args.output_dir / 'weekly-comparison.csv'}")
    print(f"Source exceptions: {args.output_dir / 'source-exceptions.csv'} "
          f"({rows[0]['source_exception_rows']} rows excluded)")
    print(f"Source releases with unknown void status: {unknown_void}")
    print(f"Planning weeks unavailable, partial or with exclusions: {unavailable}")
    print("Review these limitations before interpreting differences.")


if __name__ == "__main__":
    main()
