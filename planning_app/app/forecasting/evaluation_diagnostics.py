"""Scorecard and error diagnostics computed from saved origin-target predictions.

Every function works on the saved ``predictions`` rows of a rolling experiment, so older
runs gain the same diagnostics without being rerun.
"""

import math
import random
from bisect import bisect_left
from datetime import date, timedelta

BLOCK_WEEKS = 4
RANGE = (0.1, 0.9)
MIN_RANGE_HISTORY = 10
# England and Wales bank holidays (gov.uk), used only to test whether errors differ in those weeks.
BANK_HOLIDAYS = frozenset(date.fromisoformat(day) for day in (
    "2021-01-01", "2021-04-02", "2021-04-05", "2021-05-03", "2021-05-31", "2021-08-30", "2021-12-27", "2021-12-28",
    "2022-01-03", "2022-04-15", "2022-04-18", "2022-05-02", "2022-06-02", "2022-06-03", "2022-08-29", "2022-09-19",
    "2022-12-26", "2022-12-27",
    "2023-01-02", "2023-04-07", "2023-04-10", "2023-05-01", "2023-05-08", "2023-05-29", "2023-08-28", "2023-12-25",
    "2023-12-26",
    "2024-01-01", "2024-03-29", "2024-04-01", "2024-05-06", "2024-05-27", "2024-08-26", "2024-12-25", "2024-12-26",
    "2025-01-01", "2025-04-18", "2025-04-21", "2025-05-05", "2025-05-26", "2025-08-25", "2025-12-25", "2025-12-26",
    "2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04", "2026-05-25", "2026-08-31", "2026-12-25", "2026-12-28",
    "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31", "2027-08-30", "2027-12-27", "2027-12-28",
))
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def by_method(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    result = {}
    for row in rows:
        result.setdefault((row["model"], row["variant"]), []).append(row)
    return result


def _error(row: dict) -> float:
    """Prediction minus actual: positive means overforecast, matching saved bias."""
    return float(row["prediction"]) - float(row["actual"])


def quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def paired_block_wape_interval(
    predictions: list[dict], model: str, variant: str, *,
    block_weeks: int = 8, resamples: int = 2000, seed: int = 42,
    reference: tuple[str, str] = ("seasonal_naive", "Baseline"),
) -> dict | None:
    """Bootstrap candidate-minus-reference WAPE on shared origin-target pairs (default: seasonal naive)."""
    if block_weeks < 1 or resamples < 1:
        raise ValueError("Block length and resample count must be positive.")
    candidate = {
        (row["origin"], row["target"], row["lead"]): row
        for row in predictions if row["model"] == model and row["variant"] == variant
    }
    baseline = {
        (row["origin"], row["target"], row["lead"]): row
        for row in predictions
        if (row["model"], row["variant"]) == reference
    }
    by_target = {}
    pairs = 0
    for key in sorted(candidate.keys() & baseline.keys()):
        candidate_row, baseline_row = candidate[key], baseline[key]
        actual = float(candidate_row["actual"])
        if actual != float(baseline_row["actual"]):
            continue
        target = date.fromisoformat(candidate_row["target"])
        totals = by_target.setdefault(target, [0.0, 0.0, 0.0])
        totals[0] += abs(float(candidate_row["prediction"]) - actual)
        totals[1] += abs(float(baseline_row["prediction"]) - actual)
        totals[2] += abs(actual)
        pairs += 1
    if not by_target:
        return None

    targets = sorted(by_target)
    candidate_error = sum(values[0] for values in by_target.values())
    baseline_error = sum(values[1] for values in by_target.values())
    actual_volume = sum(values[2] for values in by_target.values())
    difference = (
        100 * (candidate_error - baseline_error) / actual_volume
        if actual_volume else None
    )
    result = {
        "pairs": pairs,
        "target_weeks": len(targets),
        "candidate_wape": 100 * candidate_error / actual_volume if actual_volume else None,
        "baseline_wape": 100 * baseline_error / actual_volume if actual_volume else None,
        "difference": difference,
        "ci_low": None,
        "ci_high": None,
        "resamples": 0,
    }
    if difference is None or len(targets) < 2 * block_weeks:
        return result

    span_weeks = (targets[-1] - targets[0]).days // 7 + 1
    block_length = min(block_weeks, span_weeks)
    if span_weeks < 2 * block_weeks:
        return result
    calendar = [targets[0] + timedelta(weeks=index) for index in range(span_weeks)]
    prefix = [(0.0, 0.0, 0.0)]
    for target in calendar:
        values = by_target.get(target, (0.0, 0.0, 0.0))
        previous = prefix[-1]
        prefix.append(tuple(previous[index] + values[index] for index in range(3)))
    blocks_per_sample = math.ceil(span_weeks / block_length)
    rng = random.Random(seed)
    differences = []
    for _ in range(resamples):
        candidate_total = baseline_total = denominator = 0.0
        for _ in range(blocks_per_sample):
            start = rng.randrange(span_weeks - block_length + 1)
            end = start + block_length
            candidate_total += prefix[end][0] - prefix[start][0]
            baseline_total += prefix[end][1] - prefix[start][1]
            denominator += prefix[end][2] - prefix[start][2]
        if denominator:
            differences.append(100 * (candidate_total - baseline_total) / denominator)
    if differences:
        result.update(
            ci_low=quantile(differences, 0.025),
            ci_high=quantile(differences, 0.975),
            resamples=len(differences),
        )
    return result


def block_metrics(rows: list[dict], horizon: int, size: int = BLOCK_WEEKS) -> dict:
    """WAPE of complete consecutive-lead totals (leads 1-4, 5-8, ...) from each forecast origin."""
    by_origin = {}
    for row in rows:
        by_origin.setdefault(row["origin"], {})[row["lead"]] = row
    error = total = 0.0
    blocks = 0
    for leads in by_origin.values():
        for first in range(1, horizon - size + 2, size):
            block = [leads.get(lead) for lead in range(first, first + size)]
            if any(row is None for row in block):
                continue
            actual = sum(float(row["actual"]) for row in block)
            error += abs(sum(float(row["prediction"]) for row in block) - actual)
            total += actual
            blocks += 1
    return {"blocks": blocks, "wape": 100 * error / total if blocks and total > 0 else None}


def prior_ranges(rows: list[dict], minimum: int = MIN_RANGE_HISTORY) -> list[dict]:
    """Attach an 80% range to each row from residuals of earlier targets at the same lead.

    Only residuals whose target week started before the row's forecast origin are used, so each
    range could have been produced at the time of the forecast.
    """
    by_lead = {}
    for row in rows:
        by_lead.setdefault(row["lead"], []).append(row)
    result = []
    for lead_rows in by_lead.values():
        ordered = sorted(lead_rows, key=lambda row: row["target"])
        targets = [row["target"] for row in ordered]
        residuals = [-_error(row) for row in ordered]
        for row in lead_rows:
            history = residuals[:bisect_left(targets, row["origin"])]
            entry = dict(row)
            if len(history) >= minimum:
                prediction = float(row["prediction"])
                entry["low"] = prediction + quantile(history, RANGE[0])
                entry["high"] = prediction + quantile(history, RANGE[1])
            result.append(entry)
    return sorted(result, key=lambda row: (row["origin"], row["lead"]))


def range_coverage(rows: list[dict]) -> dict:
    scored = [row for row in prior_ranges(rows) if "low" in row]
    if not scored:
        return {"scored": 0, "hit_rate": None, "mean_width": None}
    hits = sum(row["low"] <= float(row["actual"]) <= row["high"] for row in scored)
    return {
        "scored": len(scored), "hit_rate": 100 * hits / len(scored),
        "mean_width": sum(row["high"] - row["low"] for row in scored) / len(scored),
    }


def future_ranges(rows: list[dict], values: list, minimum: int = MIN_RANGE_HISTORY) -> list:
    """80% ranges for next forecasts from all saved residuals at each lead (all earlier than the forecast)."""
    result = []
    for index, value in enumerate(values):
        residuals = [-_error(row) for row in rows if row["lead"] == index + 1]
        if value is None or len(residuals) < minimum:
            result.append(None)
            continue
        result.append([
            str(float(value) + quantile(residuals, RANGE[0])),
            str(float(value) + quantile(residuals, RANGE[1])),
        ])
    return result


def _correlation(pairs: list[tuple[float, float]]) -> dict:
    n = len(pairs)
    result = {"n": n, "r": None, "threshold": 2 / math.sqrt(n) if n else None, "pattern": None}
    if n < 8:
        return result
    mean_x = sum(x for x, _ in pairs) / n
    mean_y = sum(y for _, y in pairs) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in pairs)
    syy = sum((y - mean_y) ** 2 for _, y in pairs)
    if not sxx or not syy:
        return result
    r = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / math.sqrt(sxx * syy)
    result.update(r=r, pattern=abs(r) > result["threshold"])
    return result


def _group_bias(rows: list[dict]) -> dict:
    errors = [_error(row) for row in rows]
    weeks = len({row["target"] for row in rows})
    actual = sum(float(row["actual"]) for row in rows)
    result = {"pairs": len(rows), "weeks": weeks, "mean_error": None, "wape": None, "pattern": None}
    if not rows:
        return result
    mean = sum(errors) / len(errors)
    result["mean_error"] = mean
    result["wape"] = 100 * sum(abs(error) for error in errors) / actual if actual > 0 else None
    if weeks >= 4 and len(errors) > 1:
        sd = math.sqrt(sum((error - mean) ** 2 for error in errors) / (len(errors) - 1))
        # Overlapping horizons repeat target weeks, so judge against unique weeks, not pairs.
        result["pattern"] = abs(mean) > 2 * sd / math.sqrt(weeks)
    return result


def has_bank_holiday(week_start: date) -> bool:
    return any(week_start + timedelta(days=offset) in BANK_HOLIDAYS for offset in range(7))


def error_patterns(rows: list[dict]) -> dict:
    """Screening checks for structure a model might still learn from the errors of one method."""
    errors = {(row["origin"], row["lead"]): _error(row) for row in rows}
    by_target = {(row["target"], row["lead"]): _error(row) for row in rows}
    origins = sorted({row["origin"] for row in rows})
    carry, within, yearly = [], [], []
    for (origin, lead), error in errors.items():
        index = origins.index(origin)
        if index and (origins[index - 1], lead) in errors:
            carry.append((errors[(origins[index - 1], lead)], error))
        if (origin, lead + 1) in errors:
            within.append((error, errors[(origin, lead + 1)]))
    for (target, lead), error in by_target.items():
        previous = (date.fromisoformat(target) - timedelta(weeks=52)).isoformat()
        if (previous, lead) in by_target:
            yearly.append((by_target[(previous, lead)], error))
    months = [
        {"month": MONTHS[number - 1], **_group_bias([row for row in rows if int(row["target"][5:7]) == number])}
        for number in range(1, 13)
    ]
    holiday = [row for row in rows if has_bank_holiday(date.fromisoformat(row["target"]))]
    ordinary = [row for row in rows if not has_bank_holiday(date.fromisoformat(row["target"]))]
    return {
        "carry_over": _correlation(carry), "within_block": _correlation(within), "yearly": _correlation(yearly),
        "months": months, "bank_holiday": _group_bias(holiday), "no_bank_holiday": _group_bias(ordinary),
    }
