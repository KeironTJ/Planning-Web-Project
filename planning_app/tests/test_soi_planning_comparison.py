import csv
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from scripts.soi_planning_comparison import compare
from scripts.soi_report_review import SOURCE_FIELDS


def source_row(order, date, week, month, value="100.25", void="FALSE"):
    return {
        "Order": str(order), "Line": "1", "Rel": "1", "AsmSeq": "0",
        "Released": "TRUE", "Week #": str(week), "Month #": str(month),
        "UOM": "EA", "Release Qty": "1", "ReleasePriceGBP": value,
        "Order Date": date, "Void": void,
    }


@pytest.fixture
def comparison_inputs(tmp_path):
    source = tmp_path / "source.csv"
    duplicate = source_row(7, "2026-08-03", 31, 8)
    with source.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=SOURCE_FIELDS)
        writer.writeheader()
        writer.writerows([
            source_row(1, "2025-08-04", 31, 8, "40"),
            source_row(11, "2026-07-27", 30, 7, "15"),
            source_row(2, "2026-08-03", 31, 8),
            source_row(3, "2026-08-03", 31, 8, "500", "TRUE"),
            source_row(4, "2026-08-10", 32, 8, "90"),
            source_row(5, "2026-08-10", 32, 8, "5", ""),
            source_row(6, "2026-08-17", 33, 8),
            source_row(8, "2026-08-24", 34, 8),
            source_row(9, "2026-08-31", 35, 9),
            duplicate, duplicate,
            {**source_row(10, "2026-08-03", 31, 8), "Line": ""},
        ])

    database = tmp_path / "capture.db"
    base = {
        "order_num": 1, "order_line": 1, "rel_num": 1, "assembly_seq": 0,
        "order_date": "2025-08-04", "release_price_gbp": "30", "void_line": False,
    }
    records = [
        base,
        {**base, "order_num": 11, "order_date": "2026-07-27", "void_line": True},
        {**base, "order_num": 2, "order_date": "2026-08-03", "release_price_gbp": "100.25"},
        {**base, "order_num": 3, "order_date": "2026-08-03", "void_line": True},
        {**base, "order_num": 4, "order_date": "2026-08-10", "release_price_gbp": "80"},
        {**base, "order_num": 5, "order_date": "2026-08-10", "void_line": None},
        {**base, "order_num": 8, "order_date": "2026-08-24"},
    ]
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript("""
            CREATE TABLE forecast_data_extracts (
                id, captured_at, rules_version, content_hash, row_count, source_settings, source
            );
            CREATE TABLE forecast_data_records (extract_id, data);
        """)
        settings = {
            "fields": list(base), "capture_environment": "testing",
            "order_date_from": "2025-08-04", "order_date_to": "2026-08-25",
        }
        conn.execute(
            "INSERT INTO forecast_data_extracts VALUES (1, ?, 'test', 'hash', ?, ?, 'bskyVA05v1')",
            ("2026-08-25T00:00:00Z", len(records), json.dumps(settings)),
        )
        conn.executemany("INSERT INTO forecast_data_records VALUES (1, ?)", [
            (json.dumps(record),) for record in records
        ])
        conn.commit()
    return source, database


def test_comparison_matches_verified_weeks_and_surfaces_gaps(comparison_inputs, tmp_path):
    source, database = comparison_inputs
    output = tmp_path / "out"
    rows = compare(source, database, 1, output)
    by_week = {(row["financial_year"], row["financial_week"]): row for row in rows}

    assert by_week["2025", "31"]["source_minus_planning_gbp"] == "10.0000"
    assert by_week["2026", "30"]["planning_nonvoid_gbp"] == "0.0000"
    assert by_week["2026", "30"]["source_minus_planning_gbp"] == "15.0000"
    matched = by_week["2026", "31"]
    assert (matched["source_nonvoid_gbp"], matched["planning_nonvoid_gbp"]) == ("100.25", "100.2500")
    assert matched["source_minus_planning_gbp"] == "0.0000"
    assert matched["source_nonvoid_releases"] == "1"
    assert matched["source_exception_rows"] == "3"
    assert (matched["extract"], matched["captured_at_utc"], matched["extract_sha256"]) == (
        "TEST-1", "2026-08-25T00:00:00Z", "hash",
    )
    flagged = by_week["2026", "32"]
    assert (flagged["source_unknown_void_releases"], flagged["source_unknown_void_gbp"]) == ("1", "5")
    assert (flagged["planning_coverage"], flagged["planning_exceptions"]) == (
        "incomplete_excluded_release", "1",
    )
    assert flagged["source_minus_planning_gbp"] == "10.0000"
    assert by_week["2026", "33"]["planning_coverage"] == "unavailable"
    for week in ("33", "34", "35"):
        assert by_week["2026", week]["planning_nonvoid_gbp"] == ""
        assert by_week["2026", week]["source_minus_planning_gbp"] == ""
    assert by_week["2026", "34"]["planning_coverage"] == "unavailable_or_partial"
    assert by_week["2026", "35"]["week_start"] == "2026-08-31"

    with (output / "source-exceptions.csv").open(newline="", encoding="utf-8") as file:
        exceptions = list(csv.DictReader(file))
    assert len(exceptions) == 3
    assert any("duplicate" in row["reason"] for row in exceptions)
    assert any("Line is required" in row["reason"] for row in exceptions)

    assert compare(source, database, 1, output) == rows
    existing = output / "source-exceptions.csv"
    existing.write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        compare(source, database, 1, output)
    assert existing.read_text(encoding="utf-8") == "changed\n"


def test_command_reports_flags_and_errors(comparison_inputs, tmp_path):
    source, database = comparison_inputs
    command = [
        sys.executable, "-m", "scripts.soi_planning_comparison",
        "--input", str(source), "--db", str(database), "--extract-id", "1",
        "--output-dir", str(tmp_path / "cli"),
    ]
    result = subprocess.run(command, cwd=Path(__file__).parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "3 rows excluded" in result.stdout
    assert "unknown void status: 1" in result.stdout
    assert "partial or with exclusions: 4" in result.stdout

    result = subprocess.run(
        [*command[:6], str(tmp_path / "missing.db"), *command[7:]],
        cwd=Path(__file__).parents[1], capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert "SOI Planning comparison failed" in result.stderr
    assert not (tmp_path / "missing.db").exists()
