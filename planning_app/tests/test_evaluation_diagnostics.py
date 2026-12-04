from datetime import date, timedelta

import pytest

from app.forecasting.evaluation_diagnostics import (
    block_metrics, error_patterns, future_ranges, has_bank_holiday, prior_ranges, range_coverage,
)


def rows_for(errors, lead=1, start=date(2024, 1, 1), actual=100.0):
    """One forecast per week at a single lead; error is prediction minus actual."""
    result = []
    for index, error in enumerate(errors):
        target = start + timedelta(weeks=index)
        result.append({
            "model": "m", "variant": "Tuned", "lead": lead, "actual": str(actual),
            "prediction": str(actual + error), "target": target.isoformat(),
            "origin": (target - timedelta(weeks=lead - 1)).isoformat(),
        })
    return result


def test_four_week_blocks_net_out_weekly_errors_and_skip_incomplete_blocks():
    origin = "2024-01-01"
    rows = [{"origin": origin, "lead": lead, "actual": "100", "prediction": str(100 + error)}
            for lead, error in zip(range(1, 7), (10, -10, 10, -10, 50, 50))]
    result = block_metrics(rows, horizon=6)
    assert result == {"blocks": 1, "wape": 0.0}


def test_ranges_use_only_errors_known_before_the_forecast_origin():
    rows = rows_for([float(n) for n in range(12)])
    ranged = {row["target"]: row for row in prior_ranges(rows)}
    targets = sorted(ranged)
    assert all("low" not in ranged[target] for target in targets[:10])
    tenth = ranged[targets[10]]
    assert tenth["low"] == pytest.approx(float(tenth["prediction"]) - 8.1)
    assert tenth["high"] == pytest.approx(float(tenth["prediction"]) - 0.9)
    changed = rows_for([float(n) for n in range(11)] + [1000.0])
    assert {k: v for k, v in prior_ranges(changed)[10].items() if k in ("low", "high")} == \
        {k: v for k, v in tenth.items() if k in ("low", "high")}
    coverage = range_coverage(rows)
    assert coverage["scored"] == 2 and coverage["hit_rate"] == 0


def test_future_ranges_need_enough_history_and_skip_missing_values():
    rows = rows_for([0.0] * 10)
    assert future_ranges(rows, ["100", None]) == [["100.0", "100.0"], None]
    assert future_ranges(rows[:9], ["100"]) == [None]


def test_error_patterns_flag_carried_over_errors_but_not_alternating_noise():
    persistent = error_patterns(rows_for([30, 31, 29, 30, -30, -31, -29, -30] * 3))
    assert persistent["carry_over"]["pattern"] is True and persistent["carry_over"]["r"] > 0.5
    alternating = error_patterns(rows_for([10, -10] * 12))
    assert alternating["carry_over"]["r"] == pytest.approx(-1)
    assert alternating["months"][0]["month"] == "Jan" and alternating["months"][0]["pairs"] == 5


def test_bank_holiday_weeks_are_compared_with_ordinary_weeks():
    assert has_bank_holiday(date(2024, 5, 6)) and has_bank_holiday(date(2024, 12, 23))
    assert not has_bank_holiday(date(2024, 6, 3))
    rows = rows_for([0.0] * 52, start=date(2024, 1, 1))
    for row in rows:
        if has_bank_holiday(date.fromisoformat(row["target"])):
            row["prediction"] = "150"
    patterns = error_patterns(rows)
    assert patterns["bank_holiday"]["mean_error"] == 50 and patterns["bank_holiday"]["weeks"] >= 6
    assert patterns["no_bank_holiday"]["mean_error"] == 0
