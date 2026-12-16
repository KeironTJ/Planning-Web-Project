from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

pytest.importorskip("sklearn", reason="optional forecasting dependencies are not installed")
pytest.importorskip("statsmodels", reason="optional forecasting dependencies are not installed")

from app.forecasting.weekly_intake import IntakeWeek, financial_year, financial_year_start
from scripts import weekly_model_tuning as tuning


def history():
    first = date(2021, 1, 4)
    last = date(2026, 11, 23)
    result = []
    for i in range((last - first).days // 7 + 1):
        start = first + timedelta(weeks=i)
        year = financial_year(start)
        result.append(IntakeWeek(
            number=(start - financial_year_start(year)).days // 7 + 1,
            start=start, partial=False, possible_shutdown=False,
            net_gbp=Decimal(1000 + i * 2 + i * 23 % 31),
        ))
    return result


def test_training_rows_use_only_completed_unflagged_prior_weeks():
    weeks = history()
    before = tuning._training_data(weeks, tuning.TEST_START)
    changed = [
        replace(week, net_gbp=Decimal(999999)) if week.start >= tuning.TEST_START else week
        for week in weeks
    ]
    assert tuning._training_data(changed, tuning.TEST_START) == before
    assert before is not None
    assert len(before.features) >= tuning.MIN_TRAINING_ROWS
    last_prior = next(i for i, week in enumerate(weeks) if week.start == tuning.TEST_START - timedelta(weeks=1))
    changed[last_prior] = replace(changed[last_prior], exceptions=1)
    assert tuning._training_data(changed, tuning.TEST_START) is None


def test_recursive_forecasts_feed_predictions_into_lags(monkeypatch):
    data = tuning._training_data(history(), tuning.FORECAST_START)
    assert data is not None
    lags = []
    monkeypatch.setattr(tuning, "_fit", lambda model, params, data: object())

    def predict(model, fitted, current, start):
        lags.append(current.last_four[:])
        return current.last_four[-1] + 1

    monkeypatch.setattr(tuning, "_predict", predict)
    starts = [tuning.FORECAST_START + timedelta(weeks=i) for i in range(5)]
    predictions = tuning._recursive("gradient_boosting", {}, data, starts)
    assert lags[0] == data.last_four
    assert lags[1] == [*data.last_four[1:], predictions[0]]
    assert predictions[-1] == data.last_four[-1] + 5


@pytest.mark.parametrize("model", [
    "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start",
])
def test_lag_one_boosting_uses_only_latest_value_and_recursive_predictions(monkeypatch, model):
    data = tuning._training_data(history(), tuning.FORECAST_START)
    assert data is not None
    training, prediction_inputs = [], []

    class Estimator:
        def __init__(self, **params):
            pass

        def fit(self, features, targets):
            training.extend(features)
            return self

        def predict(self, features):
            prediction_inputs.append(features[0])
            return [features[0][0] + 1]

    monkeypatch.setattr(tuning, "GradientBoostingRegressor", Estimator)
    starts = [tuning.FORECAST_START + timedelta(weeks=i) for i in range(3)]
    predictions = tuning._recursive(model, {}, data, starts)
    assert [row[0] for row in training] == [row[-1] for row in data.features]
    calendar = lambda start: tuning._calendar_features(model, start)
    assert all(len(row) == 1 + len(calendar(tuning.FORECAST_START)) for row in training + prediction_inputs)
    assert [row[0] for row in prediction_inputs] == [data.last_four[-1], *predictions[:-1]]
    assert training[0][1:] == pytest.approx(calendar(data.target_starts[0]))
    for start, features in zip(starts, prediction_inputs):
        assert features[1:] == pytest.approx(calendar(start))


def test_year_start_flags_mark_week_one_early_weeks_and_final_shutdown_weeks():
    flags = tuning._year_start_features
    assert flags(date(2026, 1, 5)) == [1.0, 0.0, 0.0]
    assert flags(date(2026, 1, 26)) == [0.0, 1.0, 0.0]
    assert flags(date(2026, 2, 2)) == [0.0, 0.0, 0.0]
    assert flags(date(2025, 12, 22)) == [0.0, 0.0, 1.0]
    assert flags(date(2024, 12, 23)) == [0.0, 0.0, 1.0] and flags(date(2024, 12, 30)) == [0.0, 0.0, 1.0]
    assert flags(date(2024, 12, 16)) == [0.0, 0.0, 0.0]


def test_tuning_selects_before_reserved_period_and_reports_exclusions(monkeypatch):
    calls = []

    def evaluate(model, params, samples):
        calls.append((model, params, [week.start for week, _ in samples]))
        index = tuning.CANDIDATES[model].index(params)
        return {"weeks": len(samples), "wape": str(10 - index), "mae": "1", "bias": "0"}

    monkeypatch.setattr(tuning, "_evaluate", evaluate)
    monkeypatch.setattr(tuning, "_recursive", lambda model, params, data, starts: [10.0] * len(starts))
    weeks = history()
    index = next(i for i, week in enumerate(weeks) if week.start == date(2026, 8, 3))
    weeks[index] = replace(weeks[index], exceptions=1)
    result = tuning.tune_and_forecast(weeks, date(2026, 12, 1))

    for model, params, dates in calls:
        if dates[0] < tuning.TEST_START:
            assert all(tuning.VALIDATION_START <= day < tuning.TEST_START for day in dates)
        else:
            assert all(tuning.TEST_START <= day < tuning.FORECAST_START for day in dates)
            assert params in (tuning.CANDIDATES[model][0], tuning.CANDIDATES[model][-1])
    assert "2026-08-03" in result["excluded_weeks"]
    assert "2026-08-10" in result["excluded_weeks"]
    assert len(result["forecasts"]) == 5
    assert result["forecasts"][0]["week_start"] == "2026-11-30"
    assert result["forecasts"][-1]["week_end"] == "2027-01-03"
    with pytest.raises(ValueError, match="captured on 1 December"):
        tuning.tune_and_forecast(weeks, date(2026, 11, 25))


def test_failed_candidate_is_reported_instead_of_scoring_partial_results(monkeypatch):
    weeks = history()
    target = next(week for week in weeks if week.start == tuning.VALIDATION_START)
    data = tuning._training_data(weeks, target.start)
    assert data is not None
    monkeypatch.setattr(tuning, "_fit", lambda *args: (_ for _ in ()).throw(RuntimeError("did not converge")))
    result = tuning._evaluate("arima", tuning.CANDIDATES["arima"][0], [(target, data)])
    assert result == {"error": "2025-01-06: did not converge"}


def test_reserved_actuals_cannot_change_selected_settings(monkeypatch):
    class Predictor:
        def __init__(self, amount):
            self.amount = amount

        def predict(self, features):
            return [self.amount]

    def fit(model, params, data):
        return Predictor(float(data.last_four[-1] + tuning.CANDIDATES[model].index(params)))

    monkeypatch.setattr(tuning, "_fit", fit)
    monkeypatch.setattr(
        tuning, "_predict", lambda model, fitted, data, start: fitted.predict([data.last_four])[0],
    )
    monkeypatch.setattr(tuning, "_recursive", lambda model, params, data, starts: [10.0] * len(starts))
    weeks = history()
    before = tuning.tune_and_forecast(weeks, date(2026, 12, 1))
    changed = [
        replace(week, net_gbp=week.net_gbp * 2) if week.start >= tuning.TEST_START else week
        for week in weeks
    ]
    after = tuning.tune_and_forecast(changed, date(2026, 12, 1))
    assert [entry["selected"] for entry in before["candidates"]] == [
        entry["selected"] for entry in after["candidates"]
    ]
    assert before["test"] != after["test"]


def test_seasonal_cycle_wraps_at_financial_year_boundary():
    for year in (2024, 2025):
        start = financial_year_start(year)
        last = financial_year_start(year + 1) - timedelta(weeks=1)
        assert tuning._seasonal_features(start) == pytest.approx([0.0, 1.0])
        assert tuning._seasonal_features(last)[0] < 0
        assert tuning._seasonal_features(last)[1] > 0.99


def test_seasonal_model_uses_the_same_calendar_features_for_fit_and_forecast(monkeypatch):
    observed = {}
    class Model:
        def __init__(self, **params):
            pass

        def fit(self, features, targets):
            observed["features"] = features
            return self

        def predict(self, features):
            observed["prediction"] = features[0]
            return [100.0]

    monkeypatch.setattr(tuning, "GradientBoostingRegressor", Model)
    data = tuning._training_data(history(), tuning.FORECAST_START)
    assert data is not None
    fitted = tuning._fit("gradient_boosting_seasonal", {}, data)
    tuning._predict("gradient_boosting_seasonal", fitted, data, tuning.FORECAST_START)
    assert observed["features"][-1] == data.features[-1] + tuning._seasonal_features(data.target_starts[-1])
    assert observed["prediction"] == data.last_four + tuning._seasonal_features(tuning.FORECAST_START)


def test_shutdown_overlap_is_saved_as_label_not_applied_to_forecasts(monkeypatch):
    def evaluate(model, params, samples):
        return {"weeks": len(samples), "wape": "10", "mae": "1", "bias": "0"}
    monkeypatch.setattr(tuning, "_evaluate", evaluate)
    monkeypatch.setattr(tuning, "_recursive", lambda model, params, data, starts: [10.0] * len(starts))
    monkeypatch.setattr(tuning, "_year_end_backtest", lambda weeks: {"scores": [], "excluded": []})
    periods = ((date(2026, 12, 24), date(2027, 1, 1)),)
    result = tuning.tune_and_forecast(history(), date(2026, 12, 1), periods)
    assert [row["shutdown"] for row in result["forecasts"]] == [False, False, False, True, True]
    assert result["shutdown_periods"] == [{"start": "2026-12-24", "end": "2027-01-01"}]
    assert all(value == "10.0" for row in result["forecasts"] for value in row["predictions"].values())


def test_year_end_backtest_skips_missing_actual_and_never_uses_future_lags(monkeypatch):
    seen = []
    def recursive(model, params, data, starts):
        seen.append((model, data.target_starts[-1], starts[0], params))
        return [100.0] * len(starts)
    monkeypatch.setattr(tuning, "_recursive", recursive)
    weeks = history()
    day = date(2024, 12, 23)
    weeks = [replace(week, net_gbp=None) if week.start == day else week for week in weeks]
    result = tuning._year_end_backtest(weeks)
    assert any("2024-12-23" in entry for entry in result["excluded"])
    assert all(prior < first for _, prior, first, _ in seen)
    assert all(params == tuning.CANDIDATES[model][0] for model, _, _, params in seen)
    assert len({score["weeks"] for score in result["scores"]}) == 1


def test_event_features_distinguish_scopes_and_overlap_days():
    events = (
        {"event_type": "shutdown", "scope": "all", "start": "2026-12-03", "end": "2026-12-09"},
        {"event_type": "promotion", "scope": "customer", "start": "2026-11-30", "end": "2026-12-06"},
        {"event_type": "promotion", "scope": "planning_group", "start": "2026-12-07", "end": "2026-12-13"},
    )
    features = tuning._event_features(date(2026, 11, 30), events, frozenset({"shutdown", "promotion"}))
    assert features[:2] == [1, 4]
    assert features[8:12] == [0, 0, 1, 7]
    assert features[12:] == [0, 0, 0, 0]
    assert not any(tuning._event_features(date(2026, 11, 30), events, frozenset()))


def test_event_aware_boosting_uses_recorded_events_for_predictions():
    starts = [date(2024, 1, 1) + timedelta(weeks=i) for i in range(60)]
    events = tuple({
        "event_type": "shutdown", "scope": "all", "start": start.isoformat(),
        "end": (start + timedelta(days=6)).isoformat(),
    } for start in starts[::2])
    data = tuning.TrainingData(
        features=[[100.0] * 4 for _ in starts],
        targets=[20.0 if i % 2 == 0 else 100.0 for i in range(len(starts))],
        target_weeks=[1] * len(starts), target_starts=starts, series=[], scale=100.0,
        last_four=[100.0] * 4, events=events, event_types=frozenset({"shutdown"}),
    )
    fitted = tuning._fit("gradient_boosting_events", tuning.BOOSTING_SETTINGS, data)
    shutdown = tuning._predict("gradient_boosting_events", fitted, data, starts[0])
    ordinary = tuning._predict("gradient_boosting_events", fitted, data, starts[1])
    assert shutdown < ordinary - 30


def test_live_boosting_replica_uses_last_year_week_and_zeroes_shutdowns():
    from app.forecasting.tuning_config import LIVE_SPECIFICATIONS
    first = financial_year_start(2023)
    starts = [first + timedelta(weeks=i) for i in range(156)]
    series = [10.0 + (start - financial_year_start(financial_year(start))).days // 7 for start in starts]
    target = financial_year_start(2026)
    events = ({"event_type": "shutdown", "scope": "all", "start": target.isoformat(),
               "end": (target + timedelta(days=6)).isoformat()},)
    data = tuning.TrainingData(
        features=[], targets=[], target_weeks=[], target_starts=[], series=series, scale=100.0,
        last_four=[], events=events, series_starts=starts,
    )
    params = LIVE_SPECIFICATIONS["gradient_boosting_live"]
    fitted = tuning._fit("gradient_boosting_live", params, data)
    assert tuning._predict("gradient_boosting_live", fitted, data, target) == 0
    ordinary = tuning._predict("gradient_boosting_live", fitted, data, target + timedelta(weeks=10))
    assert ordinary == pytest.approx(2000, rel=0.05)
    with pytest.raises(ValueError, match="year of weeks"):
        tuning._fit("gradient_boosting_live", params, replace(data, series=series[:60], series_starts=starts[:60]))


def test_enabled_event_type_requires_history_and_shares_comparison_targets(monkeypatch):
    seen = {}
    def evaluate(model, params, samples):
        seen[model] = [week.start for week, _ in samples]
        return {"weeks": len(samples), "wape": "10", "mae": "1", "bias": "0"}
    monkeypatch.setattr(tuning, "_evaluate", evaluate)
    monkeypatch.setattr(tuning, "_recursive", lambda model, params, data, starts: [10.0] * len(starts))
    monkeypatch.setattr(tuning, "_year_end_backtest", lambda weeks: {"scores": [], "excluded": []})
    with pytest.raises(ValueError, match="No recorded shutdown"):
        tuning.tune_and_forecast(history(), date(2026, 12, 1), event_types=frozenset({"shutdown"}))
    events = ({"name": "Shutdown", "event_type": "shutdown", "scope": "all", "scope_label": None,
               "start": "2025-03-03", "end": "2025-03-09"},)
    result = tuning.tune_and_forecast(
        history(), date(2026, 12, 1), events=events, event_types=frozenset({"shutdown"}),
    )
    assert seen["gradient_boosting_events"] == seen["gradient_boosting_seasonal"]
    assert result["event_types"] == ["shutdown"] and result["events"] == list(events)
    assert "gradient_boosting_events" in result["forecasts"][0]["predictions"]
