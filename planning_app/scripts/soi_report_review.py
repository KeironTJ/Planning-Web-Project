"""Profile copied SOI report rows from a local CSV."""

import argparse
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.forecasting.weekly_intake import financial_month, financial_year, financial_year_start


INPUT_FIELDS = (
    "record_type",
    "financial_year",
    "financial_week",
    "financial_month",
    "order_num",
    "order_line",
    "release_num",
    "assembly_seq",
    "order_date",
    "release_qty",
    "uom",
    "value_gbp",
    "void_flag",
    "released",
    "correction_origin_period",
)

SOURCE_FIELDS = (
    "Order", "Line", "Rel", "AsmSeq", "Released", "Week #", "UOM",
    "Release Qty", "ReleasePriceGBP", "Order Date", "Void", "Month #",
)

EXCEPTION_FIELDS = (
    "csv_line", "reason", "Order", "Line", "Rel", "AsmSeq", "Order Date",
    "Week #", "Month #", "Release Qty", "UOM", "ReleasePriceGBP", "Void", "Released",
)

PROFILE_FIELDS = (
    "source",
    "period_kind",
    "financial_year",
    "period",
    "financial_month",
    "intake_rows",
    "subassembly_rows",
    "orders_all",
    "orders_nonvoid",
    "orders_void",
    "orders_void_unknown",
    "releases_all",
    "releases_nonvoid",
    "releases_void",
    "releases_void_unknown",
    "released_0_releases",
    "released_1_releases",
    "released_unknown_releases",
    "va05_gbp_all",
    "va05_gbp_nonvoid",
    "va05_gbp_void",
    "va05_gbp_void_unknown",
    "allocation_correction_rows",
    "allocation_correction_gbp",
    "correction_origin_periods",
    "shop_adjustment_gbp",
    "manual_adjustment_gbp",
    "published_gbp",
    "reconstructed_gbp_nonvoid",
    "variance_gbp_nonvoid",
    "reconstructed_gbp_all",
    "variance_gbp_all",
)

QUANTITY_FIELDS = (
    "source",
    "period_kind",
    "financial_year",
    "period",
    "financial_month",
    "uom",
    "releases_all",
    "release_qty_all",
    "releases_nonvoid",
    "release_qty_nonvoid",
    "releases_void",
    "release_qty_void",
    "releases_void_unknown",
    "release_qty_void_unknown",
    "release_qty_released_0",
    "release_qty_released_1",
    "release_qty_released_unknown",
)

VOID_BUCKETS = ("nonvoid", "void", "void_unknown")
RECORD_TYPES = {
    "intake",
    "allocation_correction",
    "shop_adjustment",
    "manual_adjustment",
    "published_total",
}


@dataclass(frozen=True, order=True)
class Period:
    year: int
    week: int
    month: int


@dataclass(frozen=True)
class IntakeRow:
    period: Period
    order_num: str
    release_key: tuple[str, str, str]
    release_qty: Decimal
    uom: str
    value_gbp: Decimal
    void_flag: bool | None
    released: bool | None


@dataclass(frozen=True)
class CorrectionRow:
    period: Period
    origin_period: str
    value_gbp: Decimal


@dataclass(frozen=True)
class ValueRow:
    record_type: str
    period: Period
    value_gbp: Decimal


@dataclass
class ReviewInput:
    intake: list[IntakeRow] = field(default_factory=list)
    subassembly_periods: list[Period] = field(default_factory=list)
    corrections: list[CorrectionRow] = field(default_factory=list)
    value_rows: list[ValueRow] = field(default_factory=list)


@dataclass
class QuantityTotals:
    all_releases: set[tuple[str, str, str]] = field(default_factory=set)
    releases_by_void: dict[str, set[tuple[str, str, str]]] = field(
        default_factory=lambda: {bucket: set() for bucket in VOID_BUCKETS}
    )
    qty_by_void: dict[str, Decimal] = field(
        default_factory=lambda: {bucket: Decimal(0) for bucket in VOID_BUCKETS}
    )
    qty_by_released: dict[str, Decimal] = field(
        default_factory=lambda: {"0": Decimal(0), "1": Decimal(0), "unknown": Decimal(0)}
    )


@dataclass
class PeriodTotals:
    intake_rows: int = 0
    subassembly_rows: int = 0
    orders: dict[str, set[str]] = field(
        default_factory=lambda: {
            "all": set(),
            "nonvoid": set(),
            "void": set(),
            "void_unknown": set(),
        }
    )
    releases: dict[str, set[tuple[str, str, str]]] = field(
        default_factory=lambda: {
            "all": set(),
            "nonvoid": set(),
            "void": set(),
            "void_unknown": set(),
        }
    )
    released_counts: dict[str, int] = field(
        default_factory=lambda: {"0": 0, "1": 0, "unknown": 0}
    )
    va05_gbp: dict[str, Decimal] = field(
        default_factory=lambda: {
            "all": Decimal(0),
            "nonvoid": Decimal(0),
            "void": Decimal(0),
            "void_unknown": Decimal(0),
        }
    )
    quantities: dict[str, QuantityTotals] = field(default_factory=dict)
    correction_rows: int = 0
    correction_gbp: Decimal = Decimal(0)
    correction_origins: set[str] = field(default_factory=set)
    shop_adjustment_gbp: Decimal = Decimal(0)
    manual_adjustment_gbp: Decimal = Decimal(0)
    published_gbp: Decimal | None = None


def _financial_period(day: date) -> Period:
    year = financial_year(day)
    week = (day - financial_year_start(year)).days // 7 + 1
    return Period(year, week, financial_month(week))


def _period_keys(period: Period) -> tuple[tuple[str, int, int, int], ...]:
    return (
        ("week", period.year, period.week, period.month),
        ("month", period.year, period.month, period.month),
    )


def _required(row: dict[str, str], field_name: str, row_number: int) -> str:
    value = (row.get(field_name) or "").strip()
    if not value:
        raise ValueError(f"CSV row {row_number}: {field_name} is required.")
    return value


def _integer(row: dict[str, str], field_name: str, row_number: int) -> int:
    value = _required(row, field_name, row_number)
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"CSV row {row_number}: {field_name} must be an integer.") from exc


def _decimal(value: str, field_name: str, row_number: int, *, required: bool = True) -> Decimal | None:
    cleaned = value.strip()
    if not cleaned and not required:
        return None
    if not cleaned:
        raise ValueError(f"CSV row {row_number}: {field_name} is required.")
    try:
        result = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"CSV row {row_number}: {field_name} must be a plain decimal value.") from exc
    if not result.is_finite():
        raise ValueError(f"CSV row {row_number}: {field_name} must be finite.")
    return result


def _flag(value: str, field_name: str, row_number: int) -> bool | None:
    cleaned = value.strip().lower()
    if cleaned == "":
        return None
    if cleaned in {"0", "false"}:
        return False
    if cleaned in {"1", "true"}:
        return True
    raise ValueError(f"CSV row {row_number}: {field_name} must be 0, 1, TRUE, FALSE, or blank.")


def _order_date(value: str, row_number: int) -> date:
    try:
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
            day, month, year = (int(part) for part in value.split("/"))
            return date(year, month, day)
        if re.fullmatch(r"\d{1,7}(?:\.0+)?", value):
            serial = int(Decimal(value))
            if serial <= 0 or serial == 60:
                raise ValueError("Invalid Excel date serial")
            base = date(1899, 12, 31) if serial < 60 else date(1899, 12, 30)
            return base + timedelta(days=serial)
        return date.fromisoformat(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(
            f"CSV row {row_number}: order_date must be a valid date in DD/MM/YYYY "
            "or YYYY-MM-DD format, or a positive Excel 1900 date serial."
        ) from exc


def _period(row: dict[str, str], row_number: int) -> Period:
    year = _integer(row, "financial_year", row_number)
    week = _integer(row, "financial_week", row_number)
    month = _integer(row, "financial_month", row_number)
    if not 1 <= week <= 53 or not 1 <= month <= 12:
        raise ValueError(f"CSV row {row_number}: financial week/month is outside the SOI calendar.")
    if financial_month(week) != month:
        raise ValueError(
            f"CSV row {row_number}: financial month {month} does not match SOI week {week}."
        )
    return Period(year, week, month)


def _validate_headers(fieldnames: list[str] | None) -> None:
    if fieldnames is None:
        raise ValueError("The input CSV is empty.")
    missing = [field for field in INPUT_FIELDS if field not in fieldnames]
    if missing:
        raise ValueError("Input CSV is missing required columns: " + ", ".join(missing))


def read_input(path: Path) -> ReviewInput:
    result = ReviewInput()
    main_keys: set[tuple[str, str, str]] = set()
    published_periods: set[tuple[int, int]] = set()
    record_count = 0

    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        _validate_headers(reader.fieldnames)
        for row_number, row in enumerate(reader, start=2):
            record_count += 1
            record_type = _required(row, "record_type", row_number)
            if record_type not in RECORD_TYPES:
                raise ValueError(
                    f"CSV row {row_number}: record_type must be one of "
                    + ", ".join(sorted(RECORD_TYPES))
                    + "."
                )

            period = _period(row, row_number)

            if record_type == "intake":
                order_num = _required(row, "order_num", row_number)
                order_line = _required(row, "order_line", row_number)
                release_num = _required(row, "release_num", row_number)
                assembly = _decimal(
                    row.get("assembly_seq", ""), "assembly_seq", row_number, required=False
                )
                if assembly is not None and assembly < 0:
                    raise ValueError(f"CSV row {row_number}: assembly_seq cannot be negative.")
                order_date = _order_date(_required(row, "order_date", row_number), row_number)
                calculated_period = _financial_period(order_date)
                if calculated_period != period:
                    raise ValueError(
                        f"CSV row {row_number}: report period {period.year}-W{period.week:02d}/"
                        f"M{period.month:02d} does not match order_date "
                        f"{calculated_period.year}-W{calculated_period.week:02d}/"
                        f"M{calculated_period.month:02d}."
                    )

                if assembly is not None and assembly != 0:
                    result.subassembly_periods.append(period)
                    continue

                value_gbp = _decimal(row.get("value_gbp", ""), "value_gbp", row_number)
                if value_gbp is None:
                    raise ValueError(f"CSV row {row_number}: value_gbp is required.")
                release_key = (order_num, order_line, release_num)
                if release_key in main_keys:
                    raise ValueError(
                        f"CSV row {row_number}: duplicate main release key "
                        f"{order_num}/{order_line}/{release_num}."
                    )
                main_keys.add(release_key)
                release_qty = _decimal(row.get("release_qty", ""), "release_qty", row_number)
                if release_qty is None:
                    raise ValueError(f"CSV row {row_number}: release_qty is required.")
                uom = _required(row, "uom", row_number).upper()
                result.intake.append(IntakeRow(
                    period=period,
                    order_num=order_num,
                    release_key=release_key,
                    release_qty=release_qty,
                    uom=uom,
                    value_gbp=value_gbp,
                    void_flag=_flag(row.get("void_flag", ""), "void_flag", row_number),
                    released=_flag(row.get("released", ""), "released", row_number),
                ))
            elif record_type == "allocation_correction":
                value_gbp = _decimal(row.get("value_gbp", ""), "value_gbp", row_number)
                if value_gbp is None:
                    raise ValueError(f"CSV row {row_number}: value_gbp is required.")
                origin = _required(row, "correction_origin_period", row_number)
                if not re.fullmatch(r"\d{4}-FM(?:0[1-9]|1[0-2])", origin):
                    raise ValueError(
                        f"CSV row {row_number}: correction_origin_period must use YYYY-FMNN."
                    )
                result.corrections.append(CorrectionRow(period, origin, value_gbp))
            elif record_type in {"shop_adjustment", "manual_adjustment"}:
                value_gbp = _decimal(row.get("value_gbp", ""), "value_gbp", row_number)
                if value_gbp is None:
                    raise ValueError(f"CSV row {row_number}: value_gbp is required.")
                result.value_rows.append(ValueRow(record_type, period, value_gbp))
            else:
                value_gbp = _decimal(row.get("value_gbp", ""), "value_gbp", row_number)
                if value_gbp is None:
                    raise ValueError(f"CSV row {row_number}: value_gbp is required.")
                period_key = (period.year, period.week)
                if period_key in published_periods:
                    raise ValueError(
                        f"CSV row {row_number}: duplicate published_total for "
                        f"{period.year} week {period.week}."
                    )
                published_periods.add(period_key)
                result.value_rows.append(ValueRow(record_type, period, value_gbp))
    if record_count == 0:
        raise ValueError("The input CSV has a header but no data rows.")
    return result


def read_source(path: Path) -> tuple[ReviewInput, list[dict[str, str]], str]:
    content = path.read_bytes()
    try:
        text = content.decode("utf-8-sig")
        encoding = "UTF-8"
    except UnicodeDecodeError:
        text = content.decode("cp1252")
        encoding = "Windows-1252"

    reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
    headers = reader.fieldnames
    if headers is None:
        raise ValueError("The input CSV is empty.")
    headers = [name.strip() for name in headers]
    if len(headers) != len(set(headers)):
        raise ValueError("Input CSV contains duplicate column names.")
    missing = [name for name in SOURCE_FIELDS if name not in headers]
    if missing:
        raise ValueError("Input CSV is missing source columns: " + ", ".join(missing))
    reader.fieldnames = headers

    rows: list[tuple[int, dict[str, str]]] = []
    while True:
        line = reader.line_num + 1
        try:
            row = next(reader)
        except StopIteration:
            break
        if None in row or any(value is None for value in row.values()):
            raise ValueError(f"CSV line {line}: column count does not match the header.")
        rows.append((line, row))
    if not rows:
        raise ValueError("The input CSV has a header but no data rows.")

    main_keys: Counter[tuple[str, str, str]] = Counter()
    for line, row in rows:
        try:
            assembly = _decimal(row["AsmSeq"], "AsmSeq", line, required=False)
        except ValueError:
            continue
        if assembly is None or assembly == 0:
            key = tuple(row[name].strip() for name in ("Order", "Line", "Rel"))
            if all(key):
                main_keys[key] += 1

    result = ReviewInput()
    exceptions: list[dict[str, str]] = []
    for line, row in rows:
        try:
            assembly = _decimal(row["AsmSeq"], "AsmSeq", line, required=False)
            if assembly is not None and (assembly < 0 or assembly != assembly.to_integral_value()):
                raise ValueError(f"CSV row {line}: AsmSeq must be a non-negative integer or blank.")
            if assembly is None or assembly == 0:
                key = (
                    _required(row, "Order", line),
                    _required(row, "Line", line),
                    _required(row, "Rel", line),
                )
                if main_keys[key] > 1:
                    raise ValueError(f"CSV row {line}: duplicate main release key; all copies excluded.")

            order_date = _order_date(_required(row, "Order Date", line), line)
            period = _financial_period(order_date)
            week = _integer(row, "Week #", line)
            month = _integer(row, "Month #", line)
            if (week, month) != (period.week, period.month):
                raise ValueError(f"CSV row {line}: Week #/Month # do not match Order Date.")

            if assembly is not None and assembly != 0:
                result.subassembly_periods.append(period)
                continue

            quantity = _decimal(row["Release Qty"], "Release Qty", line)
            value = _decimal(row["ReleasePriceGBP"], "ReleasePriceGBP", line)
            if quantity is None or value is None:
                raise ValueError(f"CSV row {line}: quantity and GBP value are required.")
            result.intake.append(IntakeRow(
                period=period,
                order_num=key[0],
                release_key=key,
                release_qty=quantity,
                uom=_required(row, "UOM", line).upper(),
                value_gbp=value,
                void_flag=_flag(row["Void"], "Void", line),
                released=_flag(row["Released"], "Released", line),
            ))
        except ValueError as exc:
            exceptions.append({
                "csv_line": str(line),
                "reason": str(exc),
                **{name: row[name] for name in EXCEPTION_FIELDS[2:]},
            })
    return result, exceptions, encoding


def _get_totals(
    totals: dict[tuple[str, int, int, int], PeriodTotals],
    period: Period,
) -> tuple[PeriodTotals, PeriodTotals]:
    weekly_key, monthly_key = _period_keys(period)
    return totals.setdefault(weekly_key, PeriodTotals()), totals.setdefault(
        monthly_key, PeriodTotals()
    )


def build_outputs(data: ReviewInput, source: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    totals: dict[tuple[str, int, int, int], PeriodTotals] = {}

    for period in data.subassembly_periods:
        for bucket in _get_totals(totals, period):
            bucket.subassembly_rows += 1

    for row in data.intake:
        status = (
            "nonvoid" if row.void_flag is False
            else "void" if row.void_flag is True
            else "void_unknown"
        )
        released_status = (
            "1" if row.released is True
            else "0" if row.released is False
            else "unknown"
        )
        for bucket in _get_totals(totals, row.period):
            bucket.intake_rows += 1
            bucket.orders["all"].add(row.order_num)
            bucket.orders[status].add(row.order_num)
            bucket.releases["all"].add(row.release_key)
            bucket.releases[status].add(row.release_key)
            bucket.released_counts[released_status] += 1
            bucket.va05_gbp["all"] += row.value_gbp
            bucket.va05_gbp[status] += row.value_gbp
            quantity = bucket.quantities.setdefault(row.uom, QuantityTotals())
            quantity.all_releases.add(row.release_key)
            quantity.releases_by_void[status].add(row.release_key)
            quantity.qty_by_void[status] += row.release_qty
            quantity.qty_by_released[released_status] += row.release_qty

    for row in data.corrections:
        for bucket in _get_totals(totals, row.period):
            bucket.correction_rows += 1
            bucket.correction_gbp += row.value_gbp
            bucket.correction_origins.add(row.origin_period)

    for row in data.value_rows:
        weekly_key, monthly_key = _period_keys(row.period)
        for key in (weekly_key, monthly_key):
            bucket = totals.setdefault(key, PeriodTotals())
            if row.record_type == "shop_adjustment":
                bucket.shop_adjustment_gbp += row.value_gbp
            elif row.record_type == "manual_adjustment":
                bucket.manual_adjustment_gbp += row.value_gbp
            elif key[0] == "week":
                bucket.published_gbp = row.value_gbp

    profile_rows = []
    quantity_rows = []
    for (period_kind, year, period_number, month), bucket in sorted(totals.items()):
        has_intake = bucket.intake_rows > 0
        nonvoid_value = bucket.va05_gbp["nonvoid"]
        all_value = bucket.va05_gbp["all"]
        nonvoid_reconstruction = (
            nonvoid_value + bucket.correction_gbp + bucket.shop_adjustment_gbp
            + bucket.manual_adjustment_gbp
        )
        all_reconstruction = (
            all_value + bucket.correction_gbp + bucket.shop_adjustment_gbp
            + bucket.manual_adjustment_gbp
        )
        profile_rows.append({
            "source": source,
            "period_kind": period_kind,
            "financial_year": str(year),
            "period": str(period_number),
            "financial_month": str(month),
            "intake_rows": str(bucket.intake_rows),
            "subassembly_rows": str(bucket.subassembly_rows),
            "orders_all": str(len(bucket.orders["all"])) if has_intake else "",
            "orders_nonvoid": str(len(bucket.orders["nonvoid"])) if has_intake else "",
            "orders_void": str(len(bucket.orders["void"])) if has_intake else "",
            "orders_void_unknown": str(len(bucket.orders["void_unknown"])) if has_intake else "",
            "releases_all": str(len(bucket.releases["all"])) if has_intake else "",
            "releases_nonvoid": str(len(bucket.releases["nonvoid"])) if has_intake else "",
            "releases_void": str(len(bucket.releases["void"])) if has_intake else "",
            "releases_void_unknown": str(len(bucket.releases["void_unknown"])) if has_intake else "",
            "released_0_releases": str(bucket.released_counts["0"]) if has_intake else "",
            "released_1_releases": str(bucket.released_counts["1"]) if has_intake else "",
            "released_unknown_releases": str(bucket.released_counts["unknown"]) if has_intake else "",
            "va05_gbp_all": _decimal_text(all_value) if has_intake else "",
            "va05_gbp_nonvoid": _decimal_text(nonvoid_value) if has_intake else "",
            "va05_gbp_void": _decimal_text(bucket.va05_gbp["void"]) if has_intake else "",
            "va05_gbp_void_unknown": _decimal_text(bucket.va05_gbp["void_unknown"]) if has_intake else "",
            "allocation_correction_rows": str(bucket.correction_rows),
            "allocation_correction_gbp": _decimal_text(bucket.correction_gbp),
            "correction_origin_periods": "|".join(sorted(bucket.correction_origins)),
            "shop_adjustment_gbp": _decimal_text(bucket.shop_adjustment_gbp),
            "manual_adjustment_gbp": _decimal_text(bucket.manual_adjustment_gbp),
            "published_gbp": (
                _decimal_text(bucket.published_gbp)
                if period_kind == "week" and bucket.published_gbp is not None else ""
            ),
            "reconstructed_gbp_nonvoid": (
                _decimal_text(nonvoid_reconstruction) if has_intake else ""
            ),
            "variance_gbp_nonvoid": (
                _decimal_text(nonvoid_reconstruction - bucket.published_gbp)
                if has_intake and period_kind == "week" and bucket.published_gbp is not None else ""
            ),
            "reconstructed_gbp_all": _decimal_text(all_reconstruction) if has_intake else "",
            "variance_gbp_all": (
                _decimal_text(all_reconstruction - bucket.published_gbp)
                if has_intake and period_kind == "week" and bucket.published_gbp is not None else ""
            ),
        })

        for uom, quantity in sorted(bucket.quantities.items()):
            quantity_rows.append({
                "source": source,
                "period_kind": period_kind,
                "financial_year": str(year),
                "period": str(period_number),
                "financial_month": str(month),
                "uom": uom,
                "releases_all": str(len(quantity.all_releases)),
                "release_qty_all": _decimal_text(sum(quantity.qty_by_void.values())),
                "releases_nonvoid": str(len(quantity.releases_by_void["nonvoid"])),
                "release_qty_nonvoid": _decimal_text(quantity.qty_by_void["nonvoid"]),
                "releases_void": str(len(quantity.releases_by_void["void"])),
                "release_qty_void": _decimal_text(quantity.qty_by_void["void"]),
                "releases_void_unknown": str(len(quantity.releases_by_void["void_unknown"])),
                "release_qty_void_unknown": _decimal_text(quantity.qty_by_void["void_unknown"]),
                "release_qty_released_0": _decimal_text(quantity.qty_by_released["0"]),
                "release_qty_released_1": _decimal_text(quantity.qty_by_released["1"]),
                "release_qty_released_unknown": _decimal_text(quantity.qty_by_released["unknown"]),
            })
    return profile_rows, quantity_rows


def _decimal_text(value: Decimal) -> str:
    return format(value, "f")


def _csv_content(fieldnames: tuple[str, ...], rows: list[dict[str, str]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def write_outputs(output_dir: Path, outputs: dict[str, str]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {output_dir / name: content for name, content in outputs.items()}
    for path, content in paths.items():
        if path.exists() and path.read_text(encoding="utf-8") != content:
            raise ValueError(f"Output differs from the verified result; refusing to overwrite {path}.")
    for path, content in paths.items():
        if not path.exists():
            with path.open("x", encoding="utf-8", newline="") as file:
                file.write(content)


def review(input_path: Path, output_dir: Path) -> tuple[Path, Path]:
    data = read_input(input_path)
    profiles, quantities = build_outputs(data, input_path.stem)
    outputs = {
        "profile.csv": _csv_content(PROFILE_FIELDS, profiles),
        "quantity-by-uom.csv": _csv_content(QUANTITY_FIELDS, quantities),
    }
    write_outputs(output_dir, outputs)
    return output_dir / "profile.csv", output_dir / "quantity-by-uom.csv"


def review_source(input_path: Path, output_dir: Path) -> tuple[Path, Path, Path, str, int]:
    data, exceptions, encoding = read_source(input_path)
    profiles, quantities = build_outputs(data, input_path.stem)
    for row in profiles:
        for field_name in (
            "allocation_correction_rows", "allocation_correction_gbp", "correction_origin_periods",
            "shop_adjustment_gbp", "manual_adjustment_gbp", "published_gbp",
            "reconstructed_gbp_nonvoid", "variance_gbp_nonvoid",
            "reconstructed_gbp_all", "variance_gbp_all",
        ):
            row[field_name] = ""
    write_outputs(output_dir, {
        "profile.csv": _csv_content(PROFILE_FIELDS, profiles),
        "quantity-by-uom.csv": _csv_content(QUANTITY_FIELDS, quantities),
        "exceptions.csv": _csv_content(EXCEPTION_FIELDS, exceptions),
    })
    return (
        output_dir / "profile.csv", output_dir / "quantity-by-uom.csv",
        output_dir / "exceptions.csv", encoding, len(exceptions),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Copied SOI worksheet CSV")
    parser.add_argument("--output-dir", type=Path, required=True, help="Directory for profile CSVs")
    parser.add_argument("--normalized", action="store_true", help="Use the earlier normalized CSV format")
    args = parser.parse_args()
    try:
        if args.normalized:
            profile_path, quantity_path = review(args.input, args.output_dir)
        else:
            profile_path, quantity_path, exception_path, encoding, count = review_source(
                args.input, args.output_dir
            )
    except (OSError, csv.Error, UnicodeError, ValueError) as exc:
        parser.exit(1, f"SOI report review failed: {exc}\n")
    print(f"Profile: {profile_path}")
    print(f"Quantity detail: {quantity_path}")
    if not args.normalized:
        print(f"Input encoding: {encoding}")
        print(f"Exceptions: {exception_path} ({count} rows excluded; review before using totals)")


if __name__ == "__main__":
    main()
