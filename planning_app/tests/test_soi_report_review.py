import csv
from pathlib import Path

import pytest

from scripts.soi_report_review import INPUT_FIELDS, SOURCE_FIELDS, read_input, read_source, review, review_source


def base_row(**overrides):
    row = {
        "record_type": "intake",
        "financial_year": "2026",
        "financial_week": "31",
        "financial_month": "8",
        "order_num": "1001",
        "order_line": "1",
        "release_num": "1",
        "assembly_seq": "0",
        "order_date": "2026-08-03",
        "release_qty": "2",
        "uom": "EA",
        "value_gbp": "100.0000",
        "void_flag": "0",
        "released": "1",
        "correction_origin_period": "",
    }
    row.update(overrides)
    return row


def write_input(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=INPUT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_documented_template_matches_input_schema():
    template = Path(__file__).parents[1] / "docs" / "forecasting" / "soi-review-input-template.csv"
    with template.open(newline="", encoding="utf-8") as file:
        headers = next(csv.reader(file))
    assert tuple(headers) == INPUT_FIELDS


def test_review_profiles_intake_statuses_corrections_and_reference(tmp_path):
    intake = [
        base_row(),
        base_row(
            order_num="1002", release_num="2", release_qty="5", uom="M",
            value_gbp="50", void_flag="1", released="0",
        ),
        base_row(
            order_num="1003", release_num="3", release_qty="1", value_gbp="10",
            void_flag="", released="",
        ),
        base_row(
            assembly_seq="1", order_num="1001", release_num="1",
            value_gbp="", release_qty="2",
        ),
    ]
    rows = [
        *intake,
        base_row(
            record_type="allocation_correction", financial_week="40", financial_month="10",
            order_num="9001", order_line="", release_num="", assembly_seq="",
            order_date="", release_qty="", uom="", value_gbp="25",
            void_flag="", released="", correction_origin_period="2026-FM09",
        ),
        base_row(
            record_type="shop_adjustment", financial_week="31", value_gbp="2.5",
            order_num="", order_line="", release_num="", assembly_seq="", order_date="",
            release_qty="", uom="", void_flag="", released="",
        ),
        base_row(
            record_type="manual_adjustment", financial_week="31", value_gbp="-1",
            order_num="", order_line="", release_num="", assembly_seq="", order_date="",
            release_qty="", uom="", void_flag="", released="",
        ),
        base_row(
            record_type="published_total", financial_week="31", value_gbp="101.5",
            order_num="", order_line="", release_num="", assembly_seq="", order_date="",
            release_qty="", uom="", void_flag="", released="",
        ),
    ]
    input_path = tmp_path / "soi-2026.csv"
    write_input(input_path, rows)

    profile_path, quantity_path = review(input_path, tmp_path / "out")

    with profile_path.open(newline="", encoding="utf-8") as file:
        profile = list(csv.DictReader(file))
    weekly = next(row for row in profile if row["period_kind"] == "week" and row["period"] == "31")
    monthly = next(row for row in profile if row["period_kind"] == "month" and row["period"] == "8")
    assert weekly["orders_all"] == "3"
    assert weekly["orders_nonvoid"] == "1"
    assert weekly["orders_void"] == "1"
    assert weekly["orders_void_unknown"] == "1"
    assert weekly["releases_all"] == "3"
    assert weekly["subassembly_rows"] == "1"
    assert weekly["released_0_releases"] == "1"
    assert weekly["released_1_releases"] == "1"
    assert weekly["released_unknown_releases"] == "1"
    assert weekly["va05_gbp_all"] == "160.0000"
    assert weekly["va05_gbp_nonvoid"] == "100.0000"
    assert weekly["allocation_correction_rows"] == "0"
    assert weekly["reconstructed_gbp_nonvoid"] == "101.5000"
    assert weekly["variance_gbp_nonvoid"] == "0.0000"
    assert monthly["orders_all"] == "3"

    with quantity_path.open(newline="", encoding="utf-8") as file:
        quantities = list(csv.DictReader(file))
    ea = next(row for row in quantities if row["period_kind"] == "week" and row["uom"] == "EA")
    metres = next(row for row in quantities if row["period_kind"] == "week" and row["uom"] == "M")
    assert ea["release_qty_all"] == "3"
    assert ea["release_qty_nonvoid"] == "2"
    ea_month = next(
        row for row in quantities
        if row["period_kind"] == "month" and row["uom"] == "EA"
    )
    assert ea_month["release_qty_all"] == "3"
    assert metres["release_qty_all"] == "5"
    assert metres["release_qty_void"] == "5"

    correction_week = next(row for row in profile if row["period_kind"] == "week" and row["period"] == "40")
    assert correction_week["orders_all"] == ""
    assert correction_week["allocation_correction_rows"] == "1"
    assert correction_week["allocation_correction_gbp"] == "25"
    assert correction_week["correction_origin_periods"] == "2026-FM09"


def test_read_input_rejects_report_week_mismatch(tmp_path):
    input_path = tmp_path / "mismatch.csv"
    write_input(input_path, [base_row(financial_week="32")])
    with pytest.raises(ValueError, match="does not match order_date"):
        read_input(input_path)


@pytest.mark.parametrize("order_date", ["03/08/2026", "3/8/2026", "2026-08-03"])
def test_read_input_accepts_day_first_and_iso_dates(tmp_path, order_date):
    input_path = tmp_path / "dates.csv"
    write_input(input_path, [base_row(order_date=order_date)])
    data = read_input(input_path)
    assert data.intake[0].period.week == 31


@pytest.mark.parametrize("order_date", ["31/02/2026", "0", "13/13/2026"])
def test_read_input_rejects_invalid_dates(tmp_path, order_date):
    input_path = tmp_path / "invalid-date.csv"
    write_input(input_path, [base_row(order_date=order_date)])
    with pytest.raises(ValueError, match="CSV row 2: order_date must be a valid date"):
        read_input(input_path)


@pytest.mark.parametrize(
    ("void_flag", "released", "expected_void", "expected_released"),
    [("TRUE", "FALSE", True, False), ("false", "true", False, True)],
)
def test_read_input_accepts_boolean_flags(tmp_path, void_flag, released, expected_void, expected_released):
    input_path = tmp_path / "flags.csv"
    write_input(input_path, [base_row(void_flag=void_flag, released=released)])
    row = read_input(input_path).intake[0]
    assert row.void_flag is expected_void
    assert row.released is expected_released


def test_read_input_rejects_invalid_flag(tmp_path):
    input_path = tmp_path / "invalid-flag.csv"
    write_input(input_path, [base_row(void_flag="yes")])
    with pytest.raises(ValueError, match="CSV row 2: void_flag must be"):
        read_input(input_path)


def test_read_input_rejects_duplicate_main_release_keys(tmp_path):
    input_path = tmp_path / "duplicate.csv"
    write_input(input_path, [base_row(), base_row()])
    with pytest.raises(ValueError, match="duplicate main release key"):
        read_input(input_path)


def test_read_input_rejects_header_only_csv(tmp_path):
    input_path = tmp_path / "empty.csv"
    write_input(input_path, [])
    with pytest.raises(ValueError, match="no data rows"):
        read_input(input_path)


def test_review_refuses_to_overwrite_changed_outputs(tmp_path):
    input_path = tmp_path / "soi-2026.csv"
    write_input(input_path, [base_row()])
    output_dir = tmp_path / "out"
    profile_path, _ = review(input_path, output_dir)
    profile_path.write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match="refusing to overwrite"):
        review(input_path, output_dir)


def source_row(**overrides):
    row = {
        "Order": "1001", "Line": "1", "Rel": "1", "AsmSeq": "0",
        "Released": "TRUE", "Week #": "31", "UOM": "EA", "Release Qty": "2",
        "ReleasePriceGBP": "100.25", "Order Date": "46237", "Void": "FALSE",
        "Month #": "8",
    }
    row.update(overrides)
    return row


def write_source(path, rows, encoding="utf-8"):
    with path.open("w", newline="", encoding=encoding) as file:
        writer = csv.DictWriter(file, fieldnames=(*SOURCE_FIELDS, "Other"))
        writer.writeheader()
        writer.writerows(rows)


def test_source_review_uses_raw_columns_and_reports_unresolved_rows(tmp_path):
    input_path = tmp_path / "source.csv"
    write_source(input_path, [
        source_row(Other="caf\u00e9"),
        source_row(Order="1002", UOM="M", **{"Order Date": "03/08/2026", "Release Qty": "1.5"}),
        source_row(AsmSeq="1", **{"ReleasePriceGBP": ""}),
        source_row(Order="9000", Line="", Rel="", **{
            "Order Date": "", "Release Qty": "", "UOM": "", "ReleasePriceGBP": "25",
        }),
    ], encoding="cp1252")

    profile, quantities, exceptions, encoding, count = review_source(input_path, tmp_path / "out")
    assert encoding == "Windows-1252"
    assert count == 1
    with profile.open(newline="", encoding="utf-8") as file:
        monthly = next(row for row in csv.DictReader(file) if row["period_kind"] == "month")
    assert (monthly["orders_all"], monthly["releases_all"], monthly["subassembly_rows"]) == ("2", "2", "1")
    assert monthly["va05_gbp_all"] == "200.50"
    assert monthly["allocation_correction_gbp"] == ""
    assert monthly["reconstructed_gbp_all"] == ""
    with quantities.open(newline="", encoding="utf-8") as file:
        weekly = {row["uom"]: row for row in csv.DictReader(file) if row["period_kind"] == "week"}
    assert weekly["EA"]["release_qty_all"] == "2"
    assert weekly["M"]["release_qty_all"] == "1.5"
    with exceptions.open(newline="", encoding="utf-8") as file:
        excluded = list(csv.DictReader(file))
    assert excluded[0]["csv_line"] == "5"
    assert excluded[0]["ReleasePriceGBP"] == "25"
    assert "Line is required" in excluded[0]["reason"]


def test_source_review_excludes_all_duplicate_keys_and_invalid_dates(tmp_path):
    input_path = tmp_path / "source.csv"
    write_source(input_path, [
        source_row(),
        source_row(AsmSeq="0.00"),
        source_row(Order="1002", **{"Order Date": "0"}),
        source_row(Order="1003", **{"Order Date": "60"}),
        source_row(Order="1004", **{"Week #": "32"}),
        source_row(Order="1005", **{"Order Date": "2026-08-03"}),
    ])
    data, exceptions, encoding = read_source(input_path)
    assert encoding == "UTF-8"
    assert len(data.intake) == 1
    assert data.intake[0].order_num == "1005"
    assert len(exceptions) == 5
    assert all("duplicate main release key" in item["reason"] for item in exceptions[:2])
    assert all("order_date must be a valid date" in item["reason"] for item in exceptions[2:4])
    assert "do not match Order Date" in exceptions[4]["reason"]


def test_source_review_reports_physical_line_after_multiline_field(tmp_path):
    input_path = tmp_path / "source.csv"
    write_source(input_path, [source_row(Other="first\nsecond"), source_row(Order="1002", UOM="")])
    _, exceptions, _ = read_source(input_path)
    assert exceptions[0]["csv_line"] == "4"
    assert "UOM is required" in exceptions[0]["reason"]


def test_source_review_accepts_whitespace_in_headers(tmp_path):
    input_path = tmp_path / "source.csv"
    with input_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow([f" {name} " for name in SOURCE_FIELDS])
        row = source_row()
        writer.writerow([row[name] for name in SOURCE_FIELDS])
    data, exceptions, _ = read_source(input_path)
    assert len(data.intake) == 1
    assert exceptions == []
