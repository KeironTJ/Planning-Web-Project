import math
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


def test_tuning_cadence_reduces_candidate_origins_but_retains_latest_eligible_origin():
    weeks = history()
    dense = configuration(retrain_every=4, tuning_retrain_every=4)
    sampled = configuration(retrain_every=4, tuning_retrain_every=13)
    dense_plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), dense)
    sampled_plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), sampled)

    dense_fold, sampled_fold = dense_plan.folds[-1], sampled_plan.folds[-1]
    assert len(sampled_fold.tuning) < len(dense_fold.tuning)
    assert sampled_fold.tuning[-1].start == dense_fold.tuning[-1].start
    assert all(
        origin.start + timedelta(weeks=sampled.horizon - 1) < date(sampled_fold.year, 1, 1)
        for origin in sampled_fold.tuning
    )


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


def test_sarimax_search_starts_with_production_orders_and_requires_annual_seasonality():
    config = configuration(models=["sarimax"])
    candidates = config.candidates("sarimax")
    assert candidates[0] == {
        "order": [1, 0, 1], "seasonal_order": [1, 1, 0, 52], "trend": "n",
    }
    assert len(candidates) == 4

    search = deepcopy(DEFAULT_SEARCH)
    search["sarimax"]["seasonal_order"] = [[1, 1, 0, 12]]
    with pytest.raises(ValueError, match="period 52"):
        configuration(models=["sarimax"], search=search)


def test_sarimax_uses_saved_event_features_and_sets_known_shutdown_forecasts_to_zero(monkeypatch):
    from scripts import weekly_model_tuning

    start = date(2025, 12, 29)
    events = (
        {"event_type": "shutdown", "scope": "all", "start": "2025-12-29", "end": "2026-01-04"},
        {"event_type": "promotion", "scope": "customer", "start": "2026-01-05", "end": "2026-01-11"},
    )
    data = weekly_model_tuning.TrainingData(
        features=[], targets=[], target_weeks=[], target_starts=[], series=[0.1, float("nan"), 0.3],
        scale=100.0, last_four=[10.0, 20.0, 30.0, 40.0], events=events,
        event_types=frozenset({"promotion"}),
        series_starts=[start - timedelta(weeks=2), start - timedelta(weeks=1), start],
    )
    fitted_models = []
    forecast_features = []

    class FakeFit:
        mle_retvals = {"converged": True}

        def forecast(self, steps, exog):
            forecast_features.append(exog)
            return [0.25] * steps

    class FakeSARIMAX:
        def __init__(self, endog, exog, **kwargs):
            self.endog = endog
            self.exog = exog
            self.kwargs = kwargs
            fitted_models.append(self)

        def fit(self, **kwargs):
            return FakeFit()

    monkeypatch.setattr(weekly_model_tuning, "SARIMAX", FakeSARIMAX)
    settings = {"order": [1, 0, 1], "seasonal_order": [1, 1, 0, 52], "trend": "c"}
    prediction = rolling._recursive(
        "sarimax", settings, data, [date(2025, 12, 29), date(2026, 1, 5)],
    )

    assert fitted_models[-1].endog.tolist() == [0.1, 0.2, 0.3]
    assert fitted_models[-1].exog == [[0.0, 0.0], [0.0, 0.0], [1.0, 0.0]]
    assert forecast_features[-1] == [[1.0, 0.0], [0.0, 1.0]]
    assert prediction == [0.0, 25.0]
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


def test_split_forecast_reconciles_to_company_targets_and_uses_only_earlier_customer_history():
    rows = customer_history()
    weeks = customer_weeks(rows)
    config = customer_configuration(segmentation_model="", split_customers=["C0"])
    result = rolling.run_evaluation(weeks, date(2026, 12, 1), config, customer_rows=rows)
    assert not result["errors"]
    company = {(r["origin"], r["target"]): r["actual"] for r in result["predictions"] if r["model"] == "previous_week"}
    split = {(r["origin"], r["target"]): r["actual"] for r in result["predictions"] if r["model"] == "split"}
    assert split == company
    chosen = [entry for entry in result["selections"] if entry["model"] == "split"]
    assert {entry["stream"] for entry in chosen} == {"selected", "remainder"}
    assert all(entry["tuning_last"] < f"{entry['year']}-01-01" for entry in chosen)
    assert "growth_weight" in result["split_forecasting"]["latest"]["remainder"]
    assert all(forecast["predictions"]["split"] is not None for forecast in result["forecasts"]
               if forecast["last_year"] is not None)
    later = [
        {**row, "release_price_gbp": str(Decimal(row["release_price_gbp"]) * 7)}
        if row["customer_id"] == "C0" and row["order_date"] >= "2024-01-01" else row for row in rows
    ]
    after = rolling.run_evaluation(customer_weeks(later), date(2026, 12, 1), config, customer_rows=later)
    assert chosen == [entry for entry in after["selections"] if entry["model"] == "split"]
    with pytest.raises(ValueError, match="whole-company target"):
        customer_configuration(segmentation_model="", split_customers=["C0"], scope="customers", scope_keys=["C1"])
    with pytest.raises(ValueError, match="Not present"):
        rolling.prepare_evaluation(
            weeks, date(2026, 12, 1), customer_configuration(segmentation_model="", split_customers=["ZZ"]),
            customer_rows=rows,
        )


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


def test_each_model_can_tune_its_own_grid_and_falls_back_to_the_shared_family_grid():
    own = {**DEFAULT_SEARCH["boosting"], "max_depth": [4, 5]}
    config = configuration(
        models=["gradient_boosting_lag1", "gradient_boosting_seasonal", "gradient_boosting_live"],
        search={**DEFAULT_SEARCH, "gradient_boosting_lag1": own},
    )
    assert {item["max_depth"] for item in config.candidates("gradient_boosting_lag1")} == {4, 5}
    assert {item["max_depth"] for item in config.candidates("gradient_boosting_seasonal")} == {2}
    # The live boosting model keeps the live specification first, then its family grid.
    assert config.candidates("gradient_boosting_live")[0]["n_estimators"] == 200
    with pytest.raises(ValueError, match="Gradient boosting \\(previous week\\)"):
        configuration(models=["gradient_boosting_lag1"], search={"gradient_boosting_lag1": {**own, "max_depth": [9]}})
    with pytest.raises(ValueError):
        configuration(search={**DEFAULT_SEARCH, "unknown_model": {}})


@pytest.mark.parametrize("changes", [
    {"tuning_retrain_every": 53}, {"window": "random"}, {"metric": "bias"},
    {"retrain_every": 13, "tuning_retrain_every": 4},
    {"evaluation_start": "2022-01-01"}, {"models": ["unknown"]},
    {"search": {"regression": {"fit_intercept": ["yes"]}}},
    {"search": {**DEFAULT_SEARCH, "boosting": {**DEFAULT_SEARCH["boosting"], "n_estimators": [10000]}},
     "models": ["gradient_boosting"]},
    {"segmentation_model": "gradient_boosting_seasonal"},
    {"models": ["arima"], "segmentation_model": "arima"},
    {"segmentation_model": []},
    {"aggregation_levels": ["customer_group"]},
    {"aggregation_levels": [["customers"]]},
    {"customer_limit": 101},
    {"planned_growth": 101}, {"planned_growth": True}, {"planned_growth": "nine"},
])
def test_invalid_configuration_is_rejected(changes):
    with pytest.raises(ValueError):
        configuration(**changes)


def test_review_periods_parse_and_score_recurring_and_one_off_target_weeks():
    from app.forecasting.tuning_config import in_review_period

    config = configuration(review_periods="Year end, 12-15, 01-15\n\nSpring 2024, 2024-03-01, 2024-04-30")
    winter, spring = config.review_periods
    assert winter == {"label": "Year end", "start": "12-15", "end": "01-15", "recurring": True}
    assert spring["recurring"] is False
    assert in_review_period(winter, date(2024, 12, 30)) and in_review_period(winter, date(2025, 1, 6))
    assert not in_review_period(winter, date(2025, 1, 20)) and not in_review_period(winter, date(2024, 12, 9))
    assert in_review_period(spring, date(2024, 3, 4)) and not in_review_period(spring, date(2025, 3, 3))
    assert RollingSettings.parse(config.as_dict()) == config

    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    for period in config.review_periods:
        group = f"Review: {period['label']}"
        expected = {row["target"] for row in result["predictions"]
                    if in_review_period(period, date.fromisoformat(row["target"]))}
        saved = next(item for item in result["review_periods"] if item["group"] == group)
        assert saved["target_weeks"] == len(expected) > 0
        for (model, variant) in {(row["model"], row["variant"]) for row in result["predictions"]}:
            score = next(row for row in result["scores"]
                         if (row["model"], row["variant"], row["group"]) == (model, variant, group))
            assert score["pairs"] == sum(
                row["target"] in expected for row in result["predictions"]
                if (row["model"], row["variant"]) == (model, variant)
            )
    assert {row["target"][:4] for row in result["predictions"]
            if in_review_period(winter, date.fromisoformat(row["target"]))} >= {"2024", "2025"}


@pytest.mark.parametrize(("changes", "message"), [
    ({"review_periods": "Only two, 01-01"}, "Label, start, end"),
    ({"review_periods": "Bad, 2024-05-01, 2024-04-01"}, "must not be after"),
    ({"review_periods": "Bad, 02-30, 03-01"}, "MM-DD"),
    ({"review_periods": "A, 01-01, 01-31\na, 02-01, 02-28"}, "unique label"),
    ({"scope": "customers"}, "choose at least one"),
    ({"scope_keys": ["C1"]}, "whole-company"),
    ({"scope": "region"}, "supported forecast target"),
    ({"name": "x" * 121}, "120 characters"),
])
def test_experiment_definition_is_validated(changes, message):
    with pytest.raises(ValueError, match=message):
        configuration(**changes)


def test_scoped_target_uses_recorded_contributions_and_rejects_unknown_or_segmented_selections():
    from app.forecasting.customer_forecasting import build_scoped_weeks

    rows = customer_history()
    rows.append({**rows[1], "customer_id": "C0"})  # Conflicting label: excluded from any selection.
    weeks = customer_weeks(rows)
    scoped, target = build_scoped_weeks(rows, weeks, date(2026, 12, 1), "customers", ("C1", "C2"))
    by_start = {week.start: index for index, week in enumerate(weeks)}
    assert [week.start for week in scoped] == [week.start for week in weeks]
    assert scoped[0].net_gbp == 60  # C2 only: C1's week-0 release now has conflicting labels.
    assert scoped[1].net_gbp == 41 + 61
    assert scoped[by_start[date(2024, 2, 5)]].net_gbp == 0  # Void week: observed zero.
    assert scoped[by_start[date(2024, 3, 4)]].net_gbp is None  # Missing company week stays unavailable.
    assert 0 < float(target["share_of_company"]) < 100
    with pytest.raises(ValueError, match="Not present"):
        build_scoped_weeks(rows, weeks, date(2026, 12, 1), "customers", ("C1", "NOPE"))
    with pytest.raises(ValueError, match="Use it only with a whole-company"):
        customer_configuration(scope="customers", scope_keys=["C1"])
    config = configuration(scope="customers", scope_keys=["C2", "C1", "C1"], horizon=2, evaluation_end="2024-06-30")
    assert config.scope_keys == ("C1", "C2")
    result = rolling.run_evaluation(scoped, date(2026, 12, 1), config)
    assert all(Decimal(row["actual"]) == scoped[by_start[date.fromisoformat(row["target"])]].net_gbp
               for row in result["predictions"])


def grouped_history():
    return [{**row, "customer_group": (
        "Zero after 2022" if row["customer_id"] == "C5"
        else "Retail" if row["customer_id"] in ("C0", "C1", "C2")
        else "Trade" if row["customer_id"] else None
    )} for row in customer_history()]


def aggregate_configuration(**changes):
    search = deepcopy(DEFAULT_SEARCH)
    search["boosting"]["n_estimators"] = [3]
    return configuration(
        **{"models": ["gradient_boosting_lag1", "gradient_boosting_lag1_seasonal"],
           "segmentation_model": "gradient_boosting_lag1", "aggregation_levels": ["customers", "customer_group"],
           "customer_limit": 0, "search": search, "evaluation_end": "2024-04-28",
           "horizon": 12, "retrain_every": 13,
           "review_periods": "Winter, 12-01, 02-29\nSpring, 03-01, 05-31", **changes},
    )


def test_customer_and_group_totals_share_targets_and_reconcile_at_twelve_leads():
    rows = grouped_history()
    config = aggregate_configuration(evaluation_end="2024-06-30", retrain_every=4)
    result = rolling.run_evaluation(customer_weeks(rows), date(2026, 12, 1), config, customer_rows=rows)
    assert not result["errors"]
    methods = {}
    for row in result["predictions"]:
        methods.setdefault((row["model"], row["variant"]), {})[
            (row["origin"], row["target"], row["lead"])
        ] = Decimal(row["actual"])
    assert ("customer_sum", "Tuned") in methods and ("customer_group_sum", "Tuned") in methods
    assert all(actuals == next(iter(methods.values())) for actuals in methods.values())
    assert {row["lead"] for row in result["predictions"]} == set(range(1, 13))
    for key, result_key in (("customer_sum", "customer_forecasting"), ("customer_group_sum", "group_forecasting")):
        components = result[result_key]
        assert all(Decimal(row["max_difference_gbp"]) <= Decimal("0.000001")
                   for row in components["baseline_reconciliation"])
        assert all(entry["metric"] == "mae" for entry in components["selections"])
        for index, forecast in enumerate(result["forecasts"]):
            assert Decimal(forecast["predictions"][key]) == sum(
                Decimal(values[index]) for values in components["future"].values()
            )
        selected = [row for row in result["predictions"]
                    if row["model"] == key and row["lead"] == 2 and "Review: Winter" in row["reviews"]]
        score = next(row for row in result["scores"]
                     if row["model"] == key and row["group"] == "Review: Winter / Lead 2")
        assert {field: score[field] for field in ("pairs", "weeks", "wape", "mae", "bias")} == rolling._metrics(selected)
    assert len(result["customer_forecasting"]["streams"]) == 7  # Six prior-known customers and remainder.
    assert "group:Zero after 2022" in result["group_forecasting"]["streams"]


def test_group_and_customer_identities_are_frozen_before_tuning_and_budget_uses_actual_stream_counts():
    from app.forecasting.customer_forecasting import build_group_series

    rows = grouped_history()
    config = aggregate_configuration()
    weeks = customer_weeks(rows)
    original = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config, customer_rows=rows)
    changed = [{**row, "customer_id": "NEW", "customer_group": "New group"}
               if row["order_date"] >= "2023-01-02" else row for row in rows]
    after = rolling.prepare_evaluation(customer_weeks(changed), date(2026, 12, 1), config, customer_rows=changed)
    assert original.customers.ranking == after.customers.ranking
    assert original.groups.ranking == after.groups.ranking
    assert "customer:NEW" not in after.customers.weeks and "group:New group" not in after.groups.weeks
    for index, week in enumerate(customer_weeks(changed)):
        for components in (after.customers, after.groups):
            values = [stream[index].net_gbp for stream in components.weeks.values()]
            assert all(value is None for value in values) if week.net_gbp is None else sum(values) == week.net_gbp
    direct = rolling.prepare_evaluation(weeks, date(2026, 12, 1), replace(config, segmentation_model=""))
    streams = len(original.customers.weeks) + len(original.groups.weeks)
    assert original.fit_count == direct.fit_count + streams * (sum(
        len(config.candidates(config.segmentation_model)) * len(fold.tuning) + len(fold.evaluation)
        for fold in original.folds
    ) + 1)
    with pytest.raises(ValueError, match=r"fit budget \(7 customer streams; 4 group streams, each tuned separately\)"):
        rolling.prepare_evaluation(weeks, date(2026, 12, 1), replace(config, fit_budget=original.fit_count - 1),
                                   customer_rows=rows)
    with pytest.raises(ValueError, match="do not match company history"):
        build_group_series(rows, [replace(weeks[0], net_gbp=Decimal(9999)), *weeks[1:]], date(2026, 12, 1), config)
    assert RollingSettings.parse(config.as_dict()) == config


@pytest.mark.parametrize("phase", ["evaluation", "future"])
def test_group_component_failure_does_not_score_a_partial_total_or_drop_the_customer_total(monkeypatch, phase):
    rows = [{**row, "release_price_gbp": str(10 * Decimal(row["release_price_gbp"]))}
            if row["customer_id"] == "C4" else row for row in grouped_history()]
    config = aggregate_configuration(customer_limit=1)
    original = rolling._predictions

    def predictions(model, params, origins, horizon):
        if model == config.segmentation_model and origins[0].start >= date(2024, 1, 1) and not any(origins[0].data.last_four):
            raise RuntimeError("Synthetic group component failure")
        return original(model, params, origins, horizon)

    if phase == "evaluation":
        monkeypatch.setattr(rolling, "_predictions", predictions)
    else:
        recursive = rolling._recursive

        def forecast(model, params, data, starts):
            if model == config.segmentation_model and starts[0] > date(2026, 1, 1) and not any(data.last_four):
                raise RuntimeError("Synthetic group component failure")
            return recursive(model, params, data, starts)

        monkeypatch.setattr(rolling, "_recursive", forecast)
    result = rolling.run_evaluation(customer_weeks(rows), date(2026, 12, 1), config, customer_rows=rows)
    assert any(row["model"] == "customer_group_sum" and "Synthetic group" in row["error"] for row in result["errors"])
    if phase == "evaluation":
        assert not any(row["model"] == "customer_group_sum" for row in result["scores"] + result["predictions"])
    else:
        assert any(row["model"] == "customer_group_sum" for row in result["scores"])
        assert all("customer_group_sum" not in row["predictions"] and "customer_sum" in row["predictions"]
                   for row in result["forecasts"])
    assert any(row["model"] == "customer_sum" for row in result["scores"])


def test_run_summary_can_select_a_baseline_and_keeps_configured_defaults_out_of_the_headline():
    from app.forecasting.experiments import summarise_run

    scores = [{
        "model": model, "variant": variant, "group": "Overall", "wape": str(wape),
        "pairs": 20, "weeks": 10, "mae": "2", "bias": "1",
    } for model, variant, wape in (
        ("previous_week", "Baseline", 10), ("seasonal_naive", "Baseline", 12),
        ("gradient_boosting_lag1", "Default", 1), ("gradient_boosting_lag1", "Tuned", 15),
        ("customer_group_sum", "Tuned", 14),
    )]
    summary = summarise_run({"schema": "rolling-v1", "scores": scores})
    assert summary["winner"]["model"] == "previous_week"
    assert summary["best"]["model"] == "customer_group_sum"
    assert summary["best"]["vs_previous_week"] == 4 and summary["best"]["vs_baseline"] == 2
    assert any(row["variant"] == "Default" for row in summary["methods"])
    assert not any(row["variant"] == "Default" for row in summary["display_methods"])


def test_growth_methods_use_only_earlier_weeks_and_are_chosen_on_tuning_blocks():
    weeks = history()
    config = configuration(planned_growth="9.1")
    plan = rolling.prepare_evaluation(weeks, date(2026, 12, 1), config)
    origin = plan.folds[-1].evaluation[0]
    by_start = {week.start: week for week in weeks}
    earliest = rolling._earliest(config, origin.start)
    future = {start: replace(week, net_gbp=week.net_gbp * 5) if start >= origin.start else week
              for start, week in by_start.items()}
    assert rolling._growth_factors(future, origin.start, earliest) == origin.growth
    assert all(rolling.GROWTH_LIMITS[0] <= factor <= rolling.GROWTH_LIMITS[1] for factor in origin.growth.values())

    result = rolling.run_evaluation(weeks, date(2026, 12, 1), config)
    growth = {s["year"]: s["selected"] for s in result["selections"] if s["model"] == "seasonal_growth"}
    combined = {s["year"]: s["selected"] for s in result["selections"] if s["model"] == "combined"}
    assert set(growth) == set(combined) == {fold.year for fold in plan.folds}
    assert all(choice["growth_weight"] in rolling.COMBINATION_WEIGHTS and choice["partner"] == "regression"
               for choice in combined.values())
    factors = {o.start.isoformat(): o.growth for fold in plan.folds for o in fold.evaluation}
    seasonal = {(r["origin"], r["target"]): float(r["prediction"])
                for r in result["predictions"] if r["model"] == "seasonal_naive"}
    for row in (r for r in result["predictions"] if r["model"] == "seasonal_growth"):
        window = growth[int(row["origin"][:4])]["growth_weeks"]
        assert float(row["prediction"]) == pytest.approx(seasonal[(row["origin"], row["target"])] * factors[row["origin"]][window])

    changed = [replace(week, net_gbp=week.net_gbp * 3) if week.start >= date(2024, 1, 1) else week for week in weeks]
    after = rolling.run_evaluation(changed, date(2026, 12, 1), config)
    first = plan.folds[0].year
    assert [s for s in after["selections"] if s["year"] == first and s["model"] in ("seasonal_growth", "combined")] == \
        [s for s in result["selections"] if s["year"] == first and s["model"] in ("seasonal_growth", "combined")]


def test_future_growth_scenario_ranges_and_implied_growth_are_reported_but_not_scored():
    result = rolling.run_evaluation(history(), date(2026, 12, 1), configuration(planned_growth="9.1"))
    assert not any(row["model"] == "planned_growth" for row in result["scores"] + result["predictions"])
    assert "planned_growth" not in result["forecast_ranges"]
    for row in result["forecasts"]:
        predictions = row["predictions"]
        if row["last_year"] is None:
            assert predictions["seasonal_naive"] is None and predictions["planned_growth"] is None
            continue
        assert float(predictions["planned_growth"]) == pytest.approx(float(row["last_year"]) * 1.091)
        weight = result["growth"]["combined_growth_weight"]
        assert float(predictions["combined"]) == pytest.approx(
            weight * float(predictions["seasonal_growth"]) + (1 - weight) * float(predictions["regression"]))
    assert result["growth"]["forecast_vs_last_year"]["planned_growth"] == pytest.approx(9.1)
    for model in ("regression", "seasonal_naive", "seasonal_growth", "combined"):
        assert len(result["forecast_ranges"][model]) == 4
        for band, row in zip(result["forecast_ranges"][model], result["forecasts"]):
            if band:
                assert float(band[0]) <= float(band[1])


def test_run_summary_adds_planning_scorecard_from_saved_predictions():
    from app.forecasting.experiments import summarise_run

    result = rolling.run_evaluation(history(), date(2026, 12, 1), configuration())
    summary = summarise_run(result)
    rows = {(row["model"], row["variant"]): row for row in summary["methods"]}
    benchmark = rows[("seasonal_naive", "Baseline")]
    assert benchmark["skill"] == pytest.approx(0) and benchmark["block_skill"] == pytest.approx(0)
    for row in rows.values():
        assert row["block_wape"] is not None and row["range_scored"] > 0
        assert 0 <= row["range_hit"] <= 100


def test_optional_reference_methods_can_be_disabled_but_seasonal_baseline_remains():
    config = configuration(included_methods=[])
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    methods = {(row["model"], row["variant"]) for row in result["predictions"]}
    assert ("seasonal_naive", "Baseline") in methods
    assert not methods.intersection({
        ("previous_week", "Baseline"), ("four_week_mean", "Baseline"),
        ("seasonal_growth", "Tuned"), ("combined", "Tuned"),
    })


def test_combined_uses_a_fixed_partner_not_the_experiment_shortlist():
    from app.forecasting.tuning_config import COMBINED_PARTNER_MODELS, combined_partner_candidates

    config = configuration(
        models=["gradient_boosting#1"], included_methods=["combined"],
        search={
            **deepcopy(DEFAULT_SEARCH),
            "gradient_boosting#1": {
                "n_estimators": [5], "learning_rate": [0.2], "max_depth": [1], "min_samples_leaf": [2],
            },
        },
        evaluation_start="2025-01-06", retrain_every=13,
    )
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    selected = [item["selected"] for item in result["selections"] if item["model"] == "combined"]
    assert selected and all(
        item["partner"] in COMBINED_PARTNER_MODELS
        and item["partner_settings"] in combined_partner_candidates(item["partner"])
        for item in selected
    )


def test_saved_configurations_of_one_model_type_are_scored_as_separate_named_methods():
    from app.forecasting.tuning_config import method_labels

    small = {"n_estimators": [20], "learning_rate": [0.1], "max_depth": [1], "min_samples_leaf": [3]}
    deeper = {**small, "max_depth": [3]}
    config = configuration(
        models=["regression", "gradient_boosting_lag1#1", "gradient_boosting_lag1#2"],
        search={**deepcopy(DEFAULT_SEARCH), "gradient_boosting_lag1#1": small, "gradient_boosting_lag1#2": deeper},
        model_labels={"gradient_boosting_lag1#1": "Shallow trees", "gradient_boosting_lag1#2": "Deeper trees"},
        evaluation_start="2025-01-06", retrain_every=13,
    )
    assert config.candidates("gradient_boosting_lag1#2") == [{**{k: v[0] for k, v in deeper.items()}, "random_state": 42}]
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    models = {row["model"] for row in result["predictions"]}
    assert {"gradient_boosting_lag1#1", "gradient_boosting_lag1#2"} <= models
    shallow = [row["prediction"] for row in result["predictions"] if row["model"] == "gradient_boosting_lag1#1"]
    deep = [row["prediction"] for row in result["predictions"] if row["model"] == "gradient_boosting_lag1#2"]
    assert shallow != deep
    labels = method_labels(config.as_dict())
    assert labels["gradient_boosting_lag1#1"] == "Shallow trees" and labels["regression"] == "Linear regression"


def test_core_lock_unnamed_instances_and_label_rules():
    from app.forecasting.tuning_config import LIVE_SPECIFICATIONS, live_variants, method_labels

    locked = {**deepcopy(DEFAULT_SEARCH), "sarimax": "live"}
    # "sarimax" is both the core key and the family key, so its lock must not leak into a configuration.
    with pytest.raises(ValueError, match="parameter lists"):
        configuration(models=["sarimax", "sarimax#1"], search=locked)
    search = {**locked, "sarimax#1": DEFAULT_SEARCH["sarimax"]}
    config = configuration(models=["sarimax", "sarimax#1"], search=search)
    assert config.candidates("sarimax") == [LIVE_SPECIFICATIONS["sarimax"]]
    assert len(config.candidates("sarimax#1")) == 4
    assert ("sarimax", "Default") in live_variants(config.as_dict(), ())
    assert method_labels(config.as_dict()) == {
        "sarimax": "SARIMA (live specification)", "sarimax#1": "SARIMAX (rolling order search) #1",
    }
    assert "model_labels" not in config.as_dict()
    live_only = configuration(
        models=["sarimax", "gradient_boosting_live"],
        search={**deepcopy(DEFAULT_SEARCH), "sarimax": "live", "gradient_boosting_live": "live"},
        included_methods=["sarimax"],
    )
    live = live_variants(live_only.as_dict(), ())
    assert ("sarimax", "Default") in live
    assert ("gradient_boosting_live", "Default") not in live
    with pytest.raises(ValueError, match="only the live"):
        configuration(models=["regression"], search={**deepcopy(DEFAULT_SEARCH), "regression": "live"})
    with pytest.raises(ValueError, match="used twice"):
        configuration(models=["sarimax#1", "sarimax#2"], model_labels={"sarimax#1": "Mine", "sarimax#2": "mine"})
    with pytest.raises(ValueError, match="in the experiment"):
        configuration(models=["regression"], model_labels={"sarimax#1": "Missing"})


def test_sealed_confirmation_requires_the_live_retraining_design():
    with pytest.raises(ValueError, match="12-week horizon and weekly refits"):
        configuration(purpose="confirm")
    confirmed = configuration(purpose="confirm", horizon=12, retrain_every=1)
    assert confirmed.window == "expanding"


def test_live_boosting_replica_matches_issued_forecaster_on_identical_history():
    from app.forecasting.model_comparison import Week, _filled, forecast_boosting
    from app.forecasting.tuning_config import LIVE_SPECIFICATIONS
    from scripts import weekly_model_tuning

    weeks = history()
    events = ({"event_type": "shutdown", "scope": "all", "start": "2024-12-23", "end": "2025-01-05"},)
    origin = weeks[-1].start + timedelta(weeks=1)
    data = weekly_model_tuning._training_data(weeks, origin, events)
    assert data is not None
    starts = [origin + timedelta(weeks=index) for index in range(12)]
    issued_history = [
        Week(week.start, float(week.net_gbp), any(
            item["start"] <= week.start.isoformat() <= item["end"] for item in events
        ))
        for week in weeks
    ]
    targets = [
        Week(start, None, any(item["start"] <= start.isoformat() <= item["end"] for item in events))
        for start in starts
    ]

    issued = forecast_boosting(issued_history, _filled(issued_history), targets)
    experimental = weekly_model_tuning._recursive(
        "gradient_boosting_live", LIVE_SPECIFICATIONS["gradient_boosting_live"], data, starts,
    )

    assert experimental == pytest.approx(issued)


def test_live_sarima_replica_matches_issued_forecaster_on_identical_history():
    from app.forecasting.model_comparison import Week, _filled, forecast_sarima
    from app.forecasting.tuning_config import LIVE_SPECIFICATIONS
    from scripts import weekly_model_tuning

    weeks = history()
    events = (
        {"event_type": "shutdown", "scope": "all", "start": "2024-12-23", "end": "2025-01-05"},
        {"event_type": "promotion", "scope": "all", "start": "2025-02-03", "end": "2025-02-09"},
    )
    origin = weeks[-1].start + timedelta(weeks=1)
    data = weekly_model_tuning._training_data(weeks, origin, events)
    assert data is not None
    starts = [origin + timedelta(weeks=index) for index in range(4)]
    issued_history = [
        Week(week.start, float(week.net_gbp), any(
            item["event_type"] == "shutdown"
            and item["start"] <= week.start.isoformat() <= item["end"] for item in events
        ))
        for week in weeks
    ]
    targets = [
        Week(start, None, any(
            item["event_type"] == "shutdown"
            and item["start"] <= start.isoformat() <= item["end"] for item in events
        ))
        for start in starts
    ]

    issued = forecast_sarima(issued_history, _filled(issued_history), targets)
    experimental = weekly_model_tuning._recursive(
        "sarimax", LIVE_SPECIFICATIONS["sarimax"], data, starts,
    )

    assert experimental == pytest.approx(issued)


def test_auto_arima_validates_limits_and_records_the_orders_it_chose():
    pytest.importorskip("pmdarima", reason="Auto ARIMA needs pmdarima")
    grid = {"max_p": [1], "max_d": [1], "max_q": [1], "fourier_terms": [2], "information_criterion": ["aic"]}
    with pytest.raises(ValueError, match="Fourier pairs 0-6"):
        configuration(models=["auto_arima#1"], search={**deepcopy(DEFAULT_SEARCH), "auto_arima#1": {**grid, "max_p": [4]}})
    config = configuration(
        models=["auto_arima#1"], search={**deepcopy(DEFAULT_SEARCH), "auto_arima#1": grid},
        evaluation_start="2025-07-07", retrain_every=13, tuning_retrain_every=26,
    )
    result = rolling.run_evaluation(history(), date(2026, 12, 1), config)
    forecasts = [float(row["prediction"]) for row in result["predictions"] if row["model"] == "auto_arima#1"]
    assert forecasts and all(math.isfinite(value) for value in forecasts)
    order = result["fitted_orders"]["auto_arima#1"]
    assert len(order) == 3 and order[1] <= 1
