"""Weekly company GBP forecast: compare three models on a 12-week hold-out, then issue.

1. Series: completed financial weeks of net GBP from one saved extract. Recorded company
   shutdown weeks with no orders count as zero; other unusable weeks are filled by linear
   interpolation for fitting and left out of scoring.
2. Hold-out: the last 12 completed weeks are the test set; models fit only on earlier weeks.
3. Models: same week last year (baseline), SARIMA with a shutdown flag, and gradient boosting
   on week of year, same week last year and the shutdown flag. SARIMA and gradient boosting
   also run as separate "+ promotion" variants with a flag for recorded promotion weeks.
4. Scores: MAE, RMSE, WAPE, 4-week total WAPE, bias, skill versus baseline, MAPE and weeks
   within 10% of actual.
5. Likely range: plus or minus the 80th-percentile absolute hold-out error of non-shutdown weeks.
   The hit rate checks each hold-out week against a range built from the other weeks only.
6. Issue: refit each model on every completed week and save the next 12 weeks for monitoring.
"""

import hashlib
import json
import math
import warnings
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.extensions import db

from .business_events import snapshot_events
from .models import ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction
from .weekly_intake import explore_intake_history, financial_year, financial_year_start

HORIZON = 12
BAND = 0.10
BLOCK = 4
RANGE = 0.80
COHORT = "Weekly forecast"
MODELS = {
    "last_year": "Same week last year",
    "sarima": "SARIMA",
    "boosting": "Gradient boosting",
    "sarima_promo": "SARIMA + promotion",
    "boosting_promo": "Gradient boosting + promotion",
}
SARIMA_ORDER = (1, 0, 1)
SARIMA_SEASONAL = (1, 1, 0, 52)
BOOSTING_PARAMS = {"n_estimators": 200, "learning_rate": 0.05, "max_depth": 2, "random_state": 0}


@dataclass
class Week:
    start: date
    actual: float | None
    shutdown: bool
    promotion: bool = False

    @property
    def number(self) -> int:
        return (self.start - financial_year_start(financial_year(self.start))).days // 7 + 1


def _shutdown_ranges(events) -> list[tuple[date, date]]:
    return [
        (date.fromisoformat(event["start"]), date.fromisoformat(event["end"]))
        for event in events if event["event_type"] == "shutdown" and event["scope"] == "all"
    ]


def _promotion_ranges(events) -> list[tuple[date, date]]:
    return [
        (date.fromisoformat(event["start"]), date.fromisoformat(event["end"]))
        for event in events if event["event_type"] == "promotion"
    ]


def _is_shutdown(start: date, ranges) -> bool:
    return any(first <= start + timedelta(days=6) and last >= start for first, last in ranges)


def _week(start: date, actual: float | None, events) -> Week:
    return Week(
        start, actual, _is_shutdown(start, _shutdown_ranges(events)), _is_shutdown(start, _promotion_ranges(events)),
    )


def weekly_series(extract: ForecastDataExtract, events=None) -> list[Week]:
    """Completed weeks with net GBP; ``actual`` is None where the week cannot be used."""
    events = snapshot_events() if events is None else events
    ranges = _shutdown_ranges(events)
    rows = (data for (data,) in ForecastDataRecord.query.filter_by(extract_id=extract.id).with_entities(
        ForecastDataRecord.data,
    ).yield_per(500))
    history = explore_intake_history(rows, extract.captured_at.date(), period=extract.order_period)
    series = []
    for week in history.weeks:
        if week.partial:
            continue
        shutdown = _is_shutdown(week.start, ranges)
        if week.exceptions or (week.net_gbp is None and not (shutdown and not week.releases)):
            actual = None
        else:
            actual = float(week.net_gbp or 0)
        series.append(_week(week.start, actual, events))
    return series


def _prior_week(start: date) -> date:
    year = financial_year(start)
    return financial_year_start(year - 1) + timedelta(weeks=(start - financial_year_start(year)).days // 7)


def _filled(history: list[Week]) -> list[float]:
    """Linear interpolation across unusable weeks (ends take the nearest usable value)."""
    values = [week.actual for week in history]
    known = [index for index, value in enumerate(values) if value is not None]
    if not known:
        raise ValidationError("No usable weeks to fit.")
    result = []
    for index, value in enumerate(values):
        if value is not None:
            result.append(value)
            continue
        before = max((k for k in known if k < index), default=None)
        after = min((k for k in known if k > index), default=None)
        if before is None or after is None:
            result.append(values[before if after is None else after])
        else:
            share = (index - before) / (after - before)
            result.append(values[before] + share * (values[after] - values[before]))
    return result


def _last_year_lookup(history: list[Week], filled: list[float]) -> dict[date, float]:
    return {week.start: value for week, value in zip(history, filled)}


def forecast_last_year(history, filled, targets) -> list[float | None]:
    lookup = _last_year_lookup(history, filled)
    return [0.0 if target.shutdown else lookup.get(_prior_week(target.start)) for target in targets]


def _flags(week: Week, promotion: bool) -> list[float]:
    flags = [1.0 if week.shutdown else 0.0]
    return flags + [1.0 if week.promotion else 0.0] if promotion else flags


def fit_live_sarima(values: list[float], exog: list[list[float]]):
    from statsmodels.tsa.statespace.sarimax import SARIMAX

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return SARIMAX(
            values, exog=exog, order=SARIMA_ORDER, seasonal_order=SARIMA_SEASONAL,
            enforce_stationarity=False, enforce_invertibility=False,
        ).fit(disp=False)


def forecast_sarima(history, filled, targets, promotion: bool = False) -> list[float]:
    exog = [_flags(week, promotion) for week in history]
    future = [_flags(week, promotion) for week in targets]
    fitted = fit_live_sarima(filled, exog)
    values = fitted.forecast(steps=len(targets), exog=future)
    return [0.0 if target.shutdown else float(value) for target, value in zip(targets, values)]


def _features(week: Week, lookup: dict[date, float], promotion: bool = False) -> list[float] | None:
    last_year = lookup.get(_prior_week(week.start))
    if last_year is None:
        return None
    return [float(week.number), last_year] + _flags(week, promotion)


def forecast_boosting(history, filled, targets, promotion: bool = False) -> list[float | None]:
    from sklearn.ensemble import GradientBoostingRegressor

    lookup = _last_year_lookup(history, filled)
    pairs = [
        (features, week.actual) for week in history
        if week.actual is not None and (features := _features(week, lookup, promotion)) is not None
    ]
    if len(pairs) < 52:
        raise ValidationError("Gradient boosting needs at least a year of weeks with a usable week last year.")
    model = GradientBoostingRegressor(**BOOSTING_PARAMS)
    model.fit([features for features, _ in pairs], [actual for _, actual in pairs])
    rows = [_features(target, lookup, promotion) for target in targets]
    return [
        None if row is None else (0.0 if target.shutdown else float(model.predict([row])[0]))
        for target, row in zip(targets, rows)
    ]


FORECASTERS = {
    "last_year": forecast_last_year,
    "sarima": forecast_sarima,
    "boosting": forecast_boosting,
    "sarima_promo": lambda history, filled, targets: forecast_sarima(history, filled, targets, promotion=True),
    "boosting_promo": lambda history, filled, targets: forecast_boosting(history, filled, targets, promotion=True),
}


def scores(pairs: list[tuple[float | None, float]]) -> dict:
    pairs = [(forecast, actual) for forecast, actual in pairs if forecast is not None]
    if not pairs:
        return {
            "weeks": 0, "mae": None, "rmse": None, "wape": None, "bias": None, "bias_pct": None,
            "skill": None, "mape": None, "within": 0, "band_weeks": 0,
        }
    errors = [forecast - actual for forecast, actual in pairs]
    nonzero = [(forecast, actual) for forecast, actual in pairs if actual]
    actual_volume = sum(abs(actual) for _, actual in pairs)
    return {
        "weeks": len(pairs),
        "mae": sum(abs(error) for error in errors) / len(errors),
        "rmse": math.sqrt(sum(error * error for error in errors) / len(errors)),
        "wape": 100 * sum(abs(error) for error in errors) / actual_volume if actual_volume else None,
        "bias": sum(errors) / len(errors),
        "bias_pct": 100 * sum(errors) / actual_volume if actual_volume else None,
        "skill": None,
        "mape": 100 * sum(abs(f - a) / abs(a) for f, a in nonzero) / len(nonzero) if nonzero else None,
        "within": sum(1 for f, a in nonzero if abs(f - a) <= BAND * abs(a)),
        "band_weeks": len(nonzero),
    }


def block_wape(values: list[float | None], test: list[Week]) -> float | None:
    """WAPE on complete 4-week totals; blocks with a missing forecast or unusable week are skipped."""
    errors = volume = 0.0
    for start in range(0, len(test) - BLOCK + 1, BLOCK):
        block = list(zip(values[start:start + BLOCK], test[start:start + BLOCK]))
        if any(forecast is None or week.actual is None for forecast, week in block):
            continue
        actual = sum(week.actual for _, week in block)
        errors += abs(sum(forecast for forecast, _ in block) - actual)
        volume += abs(actual)
    return 100 * errors / volume if volume else None


def _quantile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)) - 1, 0)]


def likely_range(values: list[float | None], test: list[Week]) -> dict | None:
    """Half-width of an 80% range from hold-out errors, with a leave-one-week-out hit rate."""
    errors = [
        abs(forecast - week.actual) for forecast, week in zip(values, test)
        if forecast is not None and week.actual is not None and not week.shutdown
    ]
    if len(errors) < 2:
        return None
    hits = sum(
        1 for index, error in enumerate(errors)
        if error <= _quantile(errors[:index] + errors[index + 1:], RANGE)
    )
    return {"half_width": _quantile(errors, RANGE), "hits": hits, "weeks": len(errors)}


def _run(history: list[Week], targets: list[Week]) -> dict[str, dict]:
    filled = _filled(history)
    results = {}
    for key, forecaster in FORECASTERS.items():
        try:
            results[key] = {"values": forecaster(history, filled, targets), "error": None}
        except (ValueError, ValidationError, ArithmeticError, ImportError) as exc:
            results[key] = {"values": [None] * len(targets), "error": str(exc) or exc.__class__.__name__}
    return results


def compare(extract: ForecastDataExtract, events=None) -> dict:
    """Fit on weeks before the last 12 completed weeks and score each model on those 12 weeks."""
    series = weekly_series(extract, events)
    if len(series) < 52 * 2 + HORIZON:
        raise ValidationError("Save an extract with at least two years of completed weeks.")
    history, test = series[:-HORIZON], series[-HORIZON:]
    results = _run(history, test)
    for result in results.values():
        result["scores"] = scores([
            (forecast, week.actual) for forecast, week in zip(result["values"], test) if week.actual is not None
        ])
        result["scores"]["block_wape"] = block_wape(result["values"], test)
        result["range"] = likely_range(result["values"], test)
    baseline_values = results["last_year"]["values"]
    baseline_actuals = {
        week.start: (forecast, week.actual)
        for forecast, week in zip(baseline_values, test)
        if forecast is not None and week.actual is not None
    }
    for result in results.values():
        paired = [
            (forecast, actual, baseline)
            for forecast, week in zip(result["values"], test)
            if week.start in baseline_actuals
            and forecast is not None
            for baseline, actual in [baseline_actuals[week.start]]
        ]
        model_mae = scores([(forecast, actual) for forecast, actual, _ in paired])["mae"]
        baseline_mae = scores([(baseline, actual) for _, actual, baseline in paired])["mae"]
        result["scores"]["skill"] = (
            100 * (baseline_mae - model_mae) / baseline_mae if baseline_mae else None
        )
    events = snapshot_events() if events is None else events
    return {"series": series, "history": history, "test": test, "results": results, "events": events}


_CACHE: dict[str, dict] = {}
_SHARED_TIMEOUT = 7 * 24 * 3600


def cached_compare(extract: ForecastDataExtract, run: bool = True) -> dict | None:
    """Reuse a comparison while the extract and business calendar are unchanged.

    Results are also kept in the shared application cache so every web worker can show a
    comparison computed by another. With `run=False` only an existing result is returned.
    """
    from flask import current_app

    from app.extensions import cache

    events = snapshot_events()
    calendar = hashlib.sha256(json.dumps(events, sort_keys=True, default=str).encode()).hexdigest()
    key = f"forecast-compare:{extract.id}:{extract.content_hash}:{calendar}"
    if key in _CACHE:
        return _CACHE[key]
    try:
        shared = cache.get(key)
    except Exception:
        current_app.logger.warning("Shared cache unavailable for model comparison", exc_info=True)
        shared = None
    if shared is not None:
        _CACHE.clear()
        _CACHE[key] = shared
        return shared
    if not run:
        return None
    result = compare(extract, events)
    _CACHE.clear()
    _CACHE[key] = result
    try:
        cache.set(key, result, timeout=_SHARED_TIMEOUT)
    except Exception:
        current_app.logger.warning("Could not share model comparison across workers", exc_info=True)
    return result


def future_weeks(series: list[Week], events=None, after: date | None = None) -> list[Week]:
    """Weeks after the series up to 12 weeks from the first Monday on or after `after`.

    A Monday issue therefore starts with that week, whose orders are not yet in the completed-week
    series. Weeks already started at issue are included so date-based models can be fitted, but are not issued.
    """
    events = snapshot_events() if events is None else events
    last = series[-1].start
    after = after or last + timedelta(days=7)
    first = after + timedelta(days=(7 - after.weekday()) % 7)
    count = max((first - last).days // 7 - 1, 0) + HORIZON
    return [
        _week(start, None, events)
        for start in (last + timedelta(weeks=step) for step in range(1, count + 1))
    ]


def issued_for(extract_id: int) -> list[ForecastIssuedPrediction]:
    return ForecastIssuedPrediction.query.filter_by(extract_id=extract_id, cohort=COHORT).order_by(
        ForecastIssuedPrediction.target_week_start, ForecastIssuedPrediction.method,
    ).all()


def issue(extract: ForecastDataExtract, user_id: int | None, events=None) -> list[ForecastIssuedPrediction]:
    """Refit every model on all completed weeks and save 12 weeks from the Monday on or after today, once per extract."""
    if issued_for(extract.id):
        raise ValidationError("A forecast is already issued from this extract.")
    now = datetime.now(timezone.utc)
    if events is None:
        events = snapshot_events()
        holdout = cached_compare(extract)
    else:
        holdout = compare(extract, events)
    series = holdout["series"]
    targets = future_weeks(series, events, now.date())
    results = _run(series, targets)
    entries = [
        ForecastIssuedPrediction(
            extract_id=extract.id, extract_hash=extract.content_hash, cohort=COHORT, method=MODELS[key],
            target_week_start=target.start, issued_at=now, issued_by_id=user_id,
            forecast_gbp=Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        )
        for key, result in results.items()
        for target, value in list(zip(targets, result["values"]))[-HORIZON:]
        if value is not None and math.isfinite(value)
    ]
    if not entries:
        raise ValidationError("No model produced a forecast.")
    db.session.add_all(entries)
    db.session.add(AuditLog(
        user_id=user_id, action="forecast_weekly_issued", resource="forecast_issued_prediction",
        details=json.dumps({
            "extract_id": extract.id, "entries": len(entries),
            "holdout": {MODELS[key]: result["scores"] for key, result in holdout["results"].items()},
            "errors": {MODELS[key]: result["error"] for key, result in results.items() if result["error"]},
        }),
    ))
    db.session.commit()
    return entries
