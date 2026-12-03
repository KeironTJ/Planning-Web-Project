from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

pytest.importorskip("sklearn", reason="optional forecasting dependencies are not installed")
pytest.importorskip("statsmodels", reason="optional forecasting dependencies are not installed")

from app.forecasting.tuning_config import DEFAULT_SEARCH, RollingSettings
from app.forecasting.customer_forecasting import build_customer_series
from app.forecasting.weekly_intake import explore_intake_history, financial_year, financial_year_start
from scripts import rolling_model_tuning as rolling
from .test_weekly_model_tuning import history


def configuration(**changes):
    values = {
        "training_start": "2021-01-04", "tuning_start": "2023-01-02",
        "evaluation_start": "2024-01-01", "evaluation_end": "2025-12-28",
        "window": "expanding", "window_weeks": 104, "horizon": 4,
        "retrain_every": 4, "metric": "wape", "fit_budget": 3000,
        "models": ["regression"], "search": deepcopy(DEFAULT_SEARCH),
    }
    return RollingSettings.parse({**values, **changes})


def test_rolling_training_and_selection_never_use_fold_future_actuals():
    weeks = history()
    config = configuration()
    plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config)
    for fold in plan.folds:
        boundary = max(config.evaluation_start, date(fold.year, 1, 1))
        assert all(origin.start + timedelta(weeks=config.horizon - 1) < boundary for origin in fold.tuning)
        assert all(all(start < origin.start for start in origin.data.target_starts)
                   for origin in fold.tuning + fold.evaluation)
    original = rolling.run_evaluation(weeks, date(2026, 12, 1), config)
    changed = [replace(week, net_gbp=week.net_gbp * 3) if week.start >= date(2024, 1, 1) else week for week in weeks]
    after = rolling.run_evaluation(changed, date(2026, 12, 1), config)
    assert original["selections"][0] == after["selections"][0]
    assert original["scores"] != after["scores"]


def test_fixed_window_excludes_older_values_and_seasonal_baseline_uses_financial_week():
    config = configuration(window="fixed", window_weeks=104)
    weeks = history()
    plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config)
    by_start = {week.start: week for week in weeks}
    for fold in plan.folds:
        for origin in fold.tuning + fold.evaluation:
            assert all(origin.start - timedelta(weeks=104) <= day < origin.start for day in origin.data.target_starts)
            for week, value in zip(origin.targets, origin.seasonal):
                prior = financial_year_start(financial_year(week.start) - 1) + timedelta(weeks=week.number - 1)
                assert prior < origin.start and value == float(by_start[prior].net_gbp)
    origin = plan.folds[-1].evaluation[-1]
    changed = [replace(week, net_gbp=Decimal(999999)) if week.start < origin.start - timedelta(weeks=104) else week
               for week in weeks]
    assert rolling._data(changed, origin.start, config, (), frozenset()) == origin.data


def test_common_targets_breakdowns_and_missing_values_are_preserved():
    weeks = [replace(week, net_gbp=None) if week.start == date(2024, 3, 4) else week for week in history()]
    events = ({"event_type": "shutdown", "scope": "all", "start": "2024-12-01", "end": "2025-01-15"},)
    result = rolling.run_evaluation(weeks, date(2026, 12, 1), configuration(horizon=5, retrain_every=4), events)
    methods = {}
    for row in result["predictions"]:
        methods.setdefault((row["model"], row["variant"]), set()).add((row["origin"], row["target"], row["lead"]))
    assert all(targets == next(iter(methods.values())) for targets in methods.values())
    assert all(row["target"] != "2024-03-04" for row in result["predictions"])
    assert any(item.get("target") == "2024-03-04" for item in result["excluded"])
    assert any("overlap" in warning for warning in result["warnings"])
    overall = next(row for row in result["scores"] if row["group"] == "Overall")
    assert overall["pairs"] > overall["weeks"]
    shutdown = next(row for row in result["scores"] if row["group"] == "Recorded shutdown")
    ordinary = next(row for row in result["scores"] if row["group"] == "No shutdown recorded")
    assert shutdown["pairs"] > 0
    assert shutdown["pairs"] + ordinary["pairs"] == overall["pairs"]
    assert any(row["origin"][:4] != row["target"][:4] for row in result["predictions"])


def test_preflight_rejects_work_budget_and_future_only_event_features():
    with pytest.raises(ValueError, match="fit budget"):
        rolling.prepare_evaluation(history(), date(2026, 12, 1), configuration(fit_budget=1))
    config = configuration(models=["gradient_boosting_seasonal", "gradient_boosting_events"])
    events = ({"event_type": "promotion", "scope": "customer", "start": "2026-12-16", "end": "2027-01-31"},)
    with pytest.raises(ValueError, match="no recorded promotion"):
        rolling.prepare_evaluation(history(), date(2026, 12, 1), config, events, frozenset({"promotion"}))
    with pytest.raises(ValueError, match="completed weeks"):
        rolling.prepare_evaluation(history(), date(2026, 12, 1), configuration(evaluation_end="2026-12-31"))


def test_absent_financial_week_53_is_excluded_not_substituted():
    weeks = history()
    year = next(
        year for year in range(2022, 2026)
        if (financial_year_start(year + 1) - financial_year_start(year)).days == 371
        and (financial_year_start(year) - financial_year_start(year - 1)).days == 364
    )
    target = financial_year_start(year) + timedelta(weeks=52)
    config = configuration(
        tuning_start="2022-01-03", evaluation_start=date(target.year, 1, 1).isoformat(),
        evaluation_end=(target + timedelta(days=6)).isoformat(), retrain_every=1, horizon=1,
    )
    plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config)
    assert any(item.get("target") == target.isoformat()
               and "last-year actual unavailable" in item["reason"] for item in plan.excluded)
    assert all(week.start != target for fold in plan.folds for origin in fold.evaluation for week in origin.targets)


def test_zero_actual_groups_do_not_report_perfect_wape():
    result = rolling._metrics([{"actual": "0", "prediction": "10", "target": "2024-01-01"}])
    assert result["wape"] is None and Decimal(result["mae"]) == 10
    assert rolling._metrics([])["mae"] is None


def test_cross_year_block_is_scored_even_without_a_new_year_origin():
    config = configuration(evaluation_start="2024-12-16", evaluation_end="2025-01-12")
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    assert "2025" in result["groups"]
    assert all(row["origin"][:4] == "2024" for row in result["predictions"])
    assert any(row["target"][:4] == "2025" for row in result["predictions"])
    assert any(item["origin"] == "2025-01-01" for item in result["excluded"])


def test_model_failures_are_explicit_and_never_partially_scored(monkeypatch):
    original = rolling._predictions
    def predictions(model, params, origins, horizon):
        if model == "regression" and origins[0].start >= date(2025, 1, 1):
            raise RuntimeError("Synthetic fit failure")
        return original(model, params, origins, horizon)
    monkeypatch.setattr(rolling, "_predictions", predictions)
    result = rolling.run_evaluation(history(), date(2026, 12, 1), configuration())
    assert result["errors"] and "Synthetic fit failure" in result["errors"][0]["error"]
    assert all(row["model"] != "regression" for row in result["scores"])
    assert all(row["model"] != "regression" for row in result["predictions"])


def test_real_event_and_event_free_models_use_identical_origins_and_leads():
    search = deepcopy(DEFAULT_SEARCH)
    search["boosting"]["n_estimators"] = [5]
    config = configuration(
        models=["gradient_boosting_seasonal", "gradient_boosting_events"],
        search=search, evaluation_end="2024-03-31", retrain_every=8, horizon=4,
    )
    events = tuple({
        "event_type": "shutdown", "scope": "all",
        "start": f"{year}-12-20", "end": f"{year + 1}-01-03",
    } for year in (2021, 2022, 2023))
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config, events, frozenset({"shutdown"}))
    assert not result["errors"] and result["event_types"] == ["shutdown"]
    event_targets = {
        (row["origin"], row["target"], row["lead"])
        for row in result["predictions"] if row["model"] == "gradient_boosting_events"
    }
    plain_targets = {
        (row["origin"], row["target"], row["lead"])
        for row in result["predictions"] if row["model"] == "gradient_boosting_seasonal"
    }
    assert event_targets and event_targets == plain_targets


def customer_history():
    rows = []
    for index, week in enumerate(history()):
        if week.start == date(2024, 3, 4):
            continue
        for offset in range(7):
            customer = f"C{offset}" if offset < 6 else None
            value = (offset + 1) * 20 + index % 13 if offset < 6 else 3
            if offset == 5 and week.start >= date(2023, 1, 2):
                value = 0
            rows.append({
                "order_num": index * 10 + offset, "order_line": 1, "rel_num": 1, "assembly_seq": 0,
                "customer_id": customer, "order_date": week.start.isoformat(),
                "release_price_gbp": str(value), "void_line": week.start == date(2024, 2, 5),
            })
    return rows


def customer_configuration(**changes):
    search = deepcopy(DEFAULT_SEARCH)
    search["boosting"]["n_estimators"] = [3, 5]
    return configuration(**{
        "models": ["gradient_boosting_seasonal"], "segmentation_model": "gradient_boosting_seasonal",
        "search": search, "evaluation_end": "2024-04-28", "retrain_every": 13, "horizon": 2, **changes,
    })


def customer_weeks(rows):
    return [
        week for week in explore_intake_history(rows, date(2026, 12, 1)).weeks if not week.partial
    ]


def test_customer_series_reconcile_and_preserve_missing_zero_and_unattributed_value():
    rows = customer_history()
    rows.extend([
        {**rows[1], "customer_id": "C0"},
        {**rows[5], "assembly_seq": 1, "customer_id": "C0", "release_price_gbp": "999"},
    ])
    weeks = customer_weeks(rows)
    series = build_customer_series(rows, weeks, date(2026, 12, 1), customer_configuration())
    assert set(series.customers) == {"C1", "C2", "C3", "C4", "C5"}
    for index, week in enumerate(weeks):
        contributions = [values[index].net_gbp for values in series.weeks.values()]
        if week.net_gbp is None:
            assert all(value is None for value in contributions)
        else:
            assert sum(contributions) == week.net_gbp
    assert series.weeks["remainder"][0].net_gbp == 63  # Unselected, missing and conflicting attribution.
    by_start = {week.start: index for index, week in enumerate(weeks)}
    assert series.weeks["customer:C5"][by_start[date(2024, 1, 1)]].net_gbp == 0
    assert all(values[by_start[date(2024, 2, 5)]].net_gbp == 0 for values in series.weeks.values())
    assert all(values[by_start[date(2024, 3, 4)]].net_gbp is None for values in series.weeks.values())
    corrupted = [replace(weeks[0], net_gbp=Decimal(9999)), *weeks[1:]]
    with pytest.raises(ValueError, match="do not match company history"):
        build_customer_series(rows, corrupted, date(2026, 12, 1), customer_configuration())


def test_customer_ranking_and_tuning_do_not_use_later_customer_growth():
    rows = customer_history()
    config = customer_configuration()
    result = rolling.run_evaluation(customer_weeks(rows), date(2026, 12, 1), config, customer_rows=rows)
    changed = [
        {**row, "release_price_gbp": str(Decimal(row["release_price_gbp"]) * 5)}
        if row["order_date"] >= "2024-01-01" else row for row in rows
    ]
    changed.extend({
        **row, "order_num": row["order_num"] + 100000, "customer_id": "NEW", "release_price_gbp": "1000000",
    } for row in rows if row["customer_id"] == "C0" and row["order_date"] >= "2024-01-01")
    after = rolling.run_evaluation(customer_weeks(changed), date(2026, 12, 1), config, customer_rows=changed)
    first, second = result["customer_forecasting"], after["customer_forecasting"]
    assert first["ranking"] == second["ranking"]
    assert first["selections"] == second["selections"]
    assert first["scores"] != second["scores"]
    assert all(entry["customer_id"] != "NEW" for entry in first["ranking"]["customers"])
    during_tuning = [{**row, "customer_id": "NEW"} if row["order_date"] >= "2023-01-02" else row for row in rows]
    ranked = build_customer_series(during_tuning, customer_weeks(during_tuning), date(2026, 12, 1), config)
    assert ranked.ranking == first["ranking"]


def test_real_customer_models_share_targets_additive_baselines_and_forecasts():
    rows = customer_history()
    config = customer_configuration()
    weeks = customer_weeks(rows)
    result = rolling.run_evaluation(weeks, date(2026, 12, 1), config, customer_rows=rows)
    assert not result["errors"]
    customer = result["customer_forecasting"]
    assert customer["ranking"]["cutoff"] == "2023-01-02"
    actuals = {}
    for row in result["predictions"]:
        actuals.setdefault((row["model"], row["variant"]), {})[(row["origin"], row["target"], row["lead"])] = row["actual"]
    assert actuals and all(values == next(iter(actuals.values())) for values in actuals.values())
    assert ("customer_sum", "Tuned") in actuals
    assert all(Decimal(row["max_difference_gbp"]) <= Decimal("0.000001") for row in customer["baseline_reconciliation"])
    zero = [row for row in customer["scores"] if row["stream"] == "customer:C5"]
    assert zero and all(row["wape"] is None for row in zero)
    assert all(entry["metric"] == "mae" for entry in customer["selections"])
    for index, forecast in enumerate(result["forecasts"]):
        assert Decimal(forecast["predictions"]["customer_sum"]) == sum(
            Decimal(values[index]) for values in customer["future"].values()
        )
    plain = rolling.prepare_evaluation(weeks, date(2026, 12, 1), replace(config, segmentation_model=""))
    plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config, customer_rows=rows)
    expected_extra = 6 * sum(
        len(config.candidates(config.segmentation_model)) * len(fold.tuning) + len(fold.evaluation)
        for fold in plain.folds
    ) + 6
    assert plan.fit_count == plain.fit_count + expected_extra
    with pytest.raises(ValueError, match="fit budget"):
        rolling.prepare_evaluation(
            weeks, date(2026, 12, 1), replace(config, fit_budget=plan.fit_count - 1), customer_rows=rows,
        )
    with pytest.raises(ValueError, match="at least five customers"):
        reduced = [{**row, "customer_id": "ONE"} for row in rows]
        rolling.prepare_evaluation(customer_weeks(reduced), date(2026, 12, 1), config, customer_rows=reduced)


def test_customer_component_failure_never_scores_a_partial_company_sum(monkeypatch):
    rows = customer_history()
    original = rolling._predictions
    def predictions(model, params, origins, horizon):
        if model == "gradient_boosting_seasonal" and origins[0].start >= date(2024, 1, 1) and not any(origins[0].data.last_four):
            raise RuntimeError("Synthetic zero-stream failure")
        return original(model, params, origins, horizon)
    monkeypatch.setattr(rolling, "_predictions", predictions)
    result = rolling.run_evaluation(
        customer_weeks(rows), date(2026, 12, 1), customer_configuration(), customer_rows=rows,
    )
    assert any("Synthetic zero-stream failure" in entry["error"] for entry in result["errors"])
    assert not any(row["model"] == "customer_sum" for row in result["scores"] + result["predictions"])
    assert not any(row["model"] == "gradient_boosting_seasonal" for row in result["customer_forecasting"]["scores"])
    assert any(row["model"] == "gradient_boosting_seasonal" for row in result["scores"])


def test_customer_future_component_failure_never_returns_a_partial_sum(monkeypatch):
    rows = customer_history()
    original = rolling._recursive
    def recursive(model, params, data, starts):
        if starts[0] > date(2026, 1, 1) and not any(data.last_four):
            raise RuntimeError("Synthetic customer future failure")
        return original(model, params, data, starts)
    monkeypatch.setattr(rolling, "_recursive", recursive)
    result = rolling.run_evaluation(
        customer_weeks(rows), date(2026, 12, 1), customer_configuration(), customer_rows=rows,
    )
    assert any("Synthetic customer future failure" in entry["error"] for entry in result["errors"])
    assert all("customer_sum" not in row["predictions"] for row in result["forecasts"])
    assert "customer:C5" not in result["customer_forecasting"]["future"]
    assert any(row["model"] == "customer_sum" for row in result["scores"])


@pytest.mark.parametrize("changes", [
    {"horizon": "1.5"}, {"retrain_every": 0}, {"window": "random"}, {"metric": "bias"},
    {"evaluation_start": "2022-01-01"}, {"models": ["unknown"]},
    {"search": {"regression": {"fit_intercept": ["yes"]}}},
    {"search": {**DEFAULT_SEARCH, "boosting": {**DEFAULT_SEARCH["boosting"], "n_estimators": [10000]}},
     "models": ["gradient_boosting"]},
    {"segmentation_model": "gradient_boosting_seasonal"},
    {"models": ["arima"], "segmentation_model": "arima"},
    {"segmentation_model": []},
])
def test_invalid_configuration_is_rejected(changes):
    with pytest.raises(ValueError):
        configuration(**changes)
