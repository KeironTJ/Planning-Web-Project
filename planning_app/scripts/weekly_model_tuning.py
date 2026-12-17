"""Time-ordered development tuning and recursive weekly forecasts."""

import math
import warnings
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from statsmodels.tsa.arima.model import ARIMA
from statsmodels.tsa.statespace.sarimax import SARIMAX

from app.forecasting.tuning_config import LIVE_SPECIFICATIONS
from app.forecasting.weekly_intake import IntakeWeek, financial_year, financial_year_start, score_forecasts
from scripts.weekly_model_comparison import BOOSTING_SETTINGS, LOOKBACK, MIN_TRAINING_ROWS


VALIDATION_START = date(2025, 1, 6)
TEST_START = date(2026, 7, 6)
FORECAST_START = date(2026, 11, 30)
FORECAST_END = date(2026, 12, 28)

MODELS = {
    "regression": "Linear regression",
    "arima": "ARIMA",
    "gradient_boosting": "Gradient boosting",
    "gradient_boosting_week": "Gradient boosting + financial week",
    "gradient_boosting_seasonal": "Gradient boosting + seasonal cycle",
    "gradient_boosting_events": "Gradient boosting + business events",
}

BOOSTING_CANDIDATES = (
    BOOSTING_SETTINGS,
    {**BOOSTING_SETTINGS, "n_estimators": 100},
    {**BOOSTING_SETTINGS, "max_depth": 1},
    {**BOOSTING_SETTINGS, "min_samples_leaf": 6},
    {**BOOSTING_SETTINGS, "learning_rate": 0.1},
)
CANDIDATES = {
    "regression": ({"fit_intercept": True}, {"fit_intercept": False}),
    "arima": (
        {"order": (1, 1, 0), "trend": "n"},
        {"order": (0, 1, 1), "trend": "n"},
        {"order": (1, 1, 1), "trend": "n"},
    ),
    "gradient_boosting": BOOSTING_CANDIDATES,
    "gradient_boosting_week": BOOSTING_CANDIDATES,
    "gradient_boosting_seasonal": BOOSTING_CANDIDATES,
    "gradient_boosting_events": BOOSTING_CANDIDATES,
}


@dataclass(frozen=True)
class TrainingData:
    features: list[list[float]]
    targets: list[float]
    target_weeks: list[int]
    target_starts: list[date]
    series: list[float]
    scale: float
    last_four: list[float]
    events: tuple[dict, ...] = ()
    event_types: frozenset[str] = frozenset()
    event_rows: list[list[float]] | None = None
    series_starts: list[date] | None = None
    raw_series: list[float] | None = None


def _usable(week: IntakeWeek) -> bool:
    return not week.partial and week.net_gbp is not None and not week.exceptions


def _training_data(
    weeks: list[IntakeWeek], target_start: date, events: tuple[dict, ...] = (),
    event_types: frozenset[str] = frozenset(),
) -> TrainingData | None:
    by_start = {week.start: week for week in weeks if week.start < target_start}
    starts = [target_start - timedelta(weeks=i) for i in range(LOOKBACK, 0, -1)]
    if any(start not in by_start or not _usable(by_start[start]) for start in starts):
        return None

    def value(week: IntakeWeek) -> float:
        if week.net_gbp is None:
            raise ValueError(f"Week {week.start} has no usable value.")
        return float(week.net_gbp)

    features, targets, target_weeks, target_starts = [], [], [], []
    for week in weeks:
        if week.start >= target_start:
            break
        window = [week.start - timedelta(weeks=i) for i in range(LOOKBACK, -1, -1)]
        if all(start in by_start and _usable(by_start[start]) for start in window):
            features.append([value(by_start[start]) for start in window[:-1]])
            targets.append(value(week))
            target_weeks.append(week.number)
            target_starts.append(week.start)
    if len(targets) < MIN_TRAINING_ROWS:
        return None
    prior = [week for week in weeks if week.start < target_start and _usable(week)]
    scale = max([abs(value(week)) for week in prior] + [1.0])
    first = weeks[0].start
    series_starts = [
        first + timedelta(weeks=i) for i in range((target_start - first).days // 7)
    ]
    series = [
        value(by_start[start]) / scale if start in by_start and _usable(by_start[start]) else float("nan")
        for start in series_starts
    ]
    raw_series = [
        value(by_start[start]) if start in by_start and _usable(by_start[start]) else float("nan")
        for start in series_starts
    ]
    return TrainingData(
        features, targets, target_weeks, target_starts, series, scale,
        [value(by_start[start]) for start in starts], events, event_types,
        [_event_features(start, events, event_types) for start in target_starts] if event_types else None,
        series_starts, raw_series,
    )


def _seasonal_features(start: date) -> list[float]:
    year = financial_year(start)
    year_start = financial_year_start(year)
    weeks_in_year = (financial_year_start(year + 1) - year_start).days // 7
    phase = 2 * math.pi * ((start - year_start).days // 7) / weeks_in_year
    return [math.sin(phase), math.cos(phase)]


def _year_start_features(start: date) -> list[float]:
    """Flags for financial week 1, weeks 2-4 and the final two weeks.

    The smooth cycle cannot represent the post-shutdown order spike in week 1 or the
    near-zero shutdown weeks before it, and a one-week lag is low exactly when the spike follows.
    """
    year = financial_year(start)
    week = (start - financial_year_start(year)).days // 7 + 1
    final = (financial_year_start(year + 1) - financial_year_start(year)).days // 7
    return [float(week == 1), float(2 <= week <= 4), float(week >= final - 1)]


LAG1_MODELS = ("gradient_boosting_lag1", "gradient_boosting_lag1_seasonal", "gradient_boosting_lag1_year_start")
SEASONAL_MODELS = ("gradient_boosting_seasonal", "gradient_boosting_lag1_seasonal")


def _calendar_features(model: str, start: date) -> list[float]:
    if model in SEASONAL_MODELS:
        return _seasonal_features(start)
    if model == "gradient_boosting_lag1_year_start":
        return _seasonal_features(start) + _year_start_features(start)
    return []


def _event_features(start: date, events: tuple[dict, ...], event_types: frozenset[str]) -> list[float]:
    """Counts of overlapping recorded events and event-days, separately by type and scope."""
    end = start + timedelta(days=6)
    values = []
    for event_type in ("shutdown", "promotion"):
        for scope in ("all", "customer", "planning_group", "epicor_group"):
            matches = [
                event for event in events
                if event_type in event_types and event["event_type"] == event_type and event["scope"] == scope
                and date.fromisoformat(event["start"]) <= end and date.fromisoformat(event["end"]) >= start
            ]
            values.extend([
                float(len(matches)),
                float(sum(
                    (min(end, date.fromisoformat(event["end"])) -
                     max(start, date.fromisoformat(event["start"]))).days + 1
                    for event in matches
                )),
            ])
    return values


def _sarimax_event_features(start: date, events: tuple[dict, ...], event_types: frozenset[str]) -> list[float]:
    end = start + timedelta(days=6)

    def overlaps(event: dict, event_type: str, *, company_wide: bool = False) -> bool:
        return (
            event["event_type"] == event_type
            and (not company_wide or event["scope"] == "all")
            and date.fromisoformat(event["start"]) <= end
            and date.fromisoformat(event["end"]) >= start
        )

    shutdown = any(overlaps(event, "shutdown", company_wide=True) for event in events)
    features = [float(shutdown)]
    if "promotion" in event_types:
        features.append(float(any(overlaps(event, "promotion") for event in events)))
    return features


LIVE_BOOSTING = "gradient_boosting_live"
LIVE_BOOSTING_MIN_ROWS = 52


def _same_week_last_year(start: date) -> date:
    year = financial_year(start)
    return financial_year_start(year - 1) + timedelta(weeks=(start - financial_year_start(year)).days // 7)


def _interpolated(data: TrainingData) -> tuple[np.ndarray, np.ndarray]:
    """Raw and linearly interpolated GBP values on the training calendar, as the live models fit."""
    if data.series_starts is None or len(data.series_starts) != len(data.series):
        raise ValueError("Calendar features do not match the weekly series.")
    raw = np.asarray(data.series, dtype=float)
    known = np.flatnonzero(np.isfinite(raw))
    if not len(known):
        raise ValueError("At least one usable historical week is needed.")
    return raw * data.scale, np.interp(np.arange(len(raw)), known, raw[known]) * data.scale


def _live_interpolated(data: TrainingData) -> np.ndarray:
    raw = np.asarray(data.raw_series if data.raw_series is not None else data.series, dtype=float)
    if data.raw_series is None:
        raw *= data.scale
    known = np.flatnonzero(np.isfinite(raw))
    if not len(known):
        raise ValueError("At least one usable historical week is needed.")
    return np.interp(np.arange(len(raw)), known, raw[known])


def _live_features(start: date, filled: dict[date, float], data: TrainingData) -> list[float] | None:
    """The live boosting inputs: financial week number, same week last year and company shutdown."""
    last_year = filled.get(_same_week_last_year(start))
    if last_year is None:
        return None
    week = (start - financial_year_start(financial_year(start))).days // 7 + 1
    return [float(week), float(last_year), _sarimax_event_features(start, data.events, frozenset())[0]]


def _live_lookup(data: TrainingData) -> dict[date, float]:
    filled = _live_interpolated(data)
    return dict(zip(data.series_starts, filled.tolist()))


def _base(model: str) -> str:
    """Saved configurations ("sarimax#2") fit exactly as their model type."""
    return model.split("#", 1)[0]


def _fourier_features(start: date, terms: int) -> list[float]:
    """Sine/cosine pairs on the financial-year calendar, so 53-week years keep their phase."""
    if not terms:
        return []
    year = financial_year(start)
    year_start = financial_year_start(year)
    weeks_in_year = (financial_year_start(year + 1) - year_start).days // 7
    phase = 2 * math.pi * ((start - year_start).days // 7) / weeks_in_year
    return [function(harmonic * phase) for harmonic in range(1, terms + 1) for function in (math.sin, math.cos)]


@dataclass(frozen=True)
class AutoArimaFit:
    model: object
    columns: tuple[int, ...]
    fourier_terms: int

    @property
    def order(self) -> tuple[int, int, int]:
        return tuple(self.model.order)


@dataclass(frozen=True)
class LiveSarimaFit:
    model: object


def _auto_arima_rows(starts: list[date], data: TrainingData, terms: int) -> np.ndarray:
    return np.asarray([
        _sarimax_event_features(start, data.events, data.event_types) + _fourier_features(start, terms)
        for start in starts
    ], dtype=float)


def _fit_auto_arima(params: dict, data: TrainingData) -> AutoArimaFit:
    try:
        import pmdarima
    except ImportError as exc:
        raise RuntimeError("Auto ARIMA needs the pmdarima package.") from exc
    _, values = _interpolated(data)
    values = values / data.scale
    rows = _auto_arima_rows(data.series_starts, data, params["fourier_terms"])
    # An input that never varies in training (e.g. no promotion yet) cannot be estimated.
    columns = tuple(index for index in range(rows.shape[1]) if np.ptp(rows[:, index]) > 0)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            model = pmdarima.auto_arima(
                values, X=rows[:, columns] if columns else None, seasonal=False, stepwise=True,
                start_p=0, start_q=0, max_p=params["max_p"], max_d=params["max_d"], max_q=params["max_q"],
                information_criterion=params["information_criterion"], error_action="ignore",
                suppress_warnings=True, maxiter=50,
            )
        except (ValueError, np.linalg.LinAlgError) as exc:
            raise RuntimeError(f"Auto ARIMA found no model that fits: {exc}") from exc
    return AutoArimaFit(model, columns, params["fourier_terms"])


def _auto_arima_forecast(fitted: AutoArimaFit, data: TrainingData, starts: list[date]) -> list[float]:
    rows = _auto_arima_rows(starts, data, fitted.fourier_terms)
    values = fitted.model.predict(n_periods=len(starts), X=rows[:, fitted.columns] if fitted.columns else None)
    return [0.0 if row[0] else float(value) * data.scale for value, row in zip(values, rows, strict=True)]


def _fit(model: str, params: dict, data: TrainingData):
    model = _base(model)
    if model == "auto_arima":
        return _fit_auto_arima(params, data)
    if model == LIVE_BOOSTING:
        raw, _ = _interpolated(data)
        lookup = _live_lookup(data)
        rows, targets = [], []
        for start, actual in zip(data.series_starts, raw):
            features = _live_features(start, lookup, data) if math.isfinite(actual) else None
            if features is not None:
                rows.append(features)
                targets.append(float(actual))
        if len(rows) < LIVE_BOOSTING_MIN_ROWS:
            raise ValueError("Live-specification boosting needs a year of weeks with a usable week last year.")
        return GradientBoostingRegressor(**params).fit(rows, targets)
    if model == "regression":
        return LinearRegression(**params).fit([[row[-1]] for row in data.features], data.targets)
    if model == "arima":
        fitted = ARIMA(data.series, **params).fit(method_kwargs={"method": "powell", "maxiter": 500})
        if not fitted.mle_retvals.get("converged", False):
            raise RuntimeError("ARIMA did not converge.")
        return fitted
    if model == "sarimax":
        if data.series_starts is None or len(data.series_starts) != len(data.series):
            raise ValueError("SARIMAX calendar features do not match the weekly series.")
        if params == LIVE_SPECIFICATIONS["sarimax"]:
            from app.forecasting.model_comparison import fit_live_sarima

            filled = _live_interpolated(data)
            exog = [
                _sarimax_event_features(start, data.events, frozenset())
                for start in data.series_starts
            ]
            return LiveSarimaFit(fit_live_sarima(filled.tolist(), exog))
        exog = [
            _sarimax_event_features(start, data.events, data.event_types)
            for start in data.series_starts
        ]
        values = np.asarray(data.series, dtype=float)
        known = np.flatnonzero(np.isfinite(values))
        if not len(known):
            raise ValueError("SARIMAX needs at least one usable historical week.")
        values = np.interp(np.arange(len(values)), known, values[known])
        fitted = SARIMAX(
            values, exog=exog, **params, enforce_stationarity=False, enforce_invertibility=False,
        ).fit(disp=False, maxiter=500)
        if not fitted.mle_retvals.get("converged", False):
            raise RuntimeError("SARIMAX did not converge.")
        return fitted
    features = data.features
    if model in LAG1_MODELS:
        features = [[row[-1]] for row in data.features]
    if model == "gradient_boosting_week":
        features = [row + [week] for row, week in zip(features, data.target_weeks)]
    elif model in SEASONAL_MODELS or model == "gradient_boosting_lag1_year_start":
        features = [row + _calendar_features(model, start) for row, start in zip(features, data.target_starts)]
    elif model == "gradient_boosting_events":
        event_rows = data.event_rows
        if event_rows is None:
            event_rows = [_event_features(start, data.events, data.event_types) for start in data.target_starts]
        features = [
            row + _seasonal_features(start) + event_row
            for row, start, event_row in zip(features, data.target_starts, event_rows)
        ]
    return GradientBoostingRegressor(**params).fit(features, data.targets)


def _predict(model: str, fitted, data: TrainingData, start: date) -> float:
    model = _base(model)
    if model == "auto_arima":
        prediction = _auto_arima_forecast(fitted, data, [start])[0]
    elif model == LIVE_BOOSTING:
        features = _live_features(start, _live_lookup(data), data)
        if features is None:
            raise ValueError(f"{start}: no same financial week last year for live-specification boosting.")
        prediction = 0.0 if features[2] else float(fitted.predict([features])[0])
    elif model == "sarimax":
        live_fit = isinstance(fitted, LiveSarimaFit)
        event_types = frozenset() if live_fit else data.event_types
        exog = [_sarimax_event_features(start, data.events, event_types)]
        scale = 1 if live_fit else data.scale
        fitted_model = fitted.model if isinstance(fitted, LiveSarimaFit) else fitted
        prediction = 0.0 if exog[0][0] else float(fitted_model.forecast(steps=1, exog=exog)[0]) * scale
    elif model == "arima":
        prediction = float(fitted.forecast(steps=1)[0]) * data.scale
    else:
        features = [data.last_four[-1]] if model == "regression" or model in LAG1_MODELS else data.last_four[:]
        if model == "gradient_boosting_week":
            year = financial_year(start)
            features.append((start - financial_year_start(year)).days // 7 + 1)
        elif model in SEASONAL_MODELS or model == "gradient_boosting_lag1_year_start":
            features.extend(_calendar_features(model, start))
        elif model == "gradient_boosting_events":
            features.extend(_seasonal_features(start) + _event_features(start, data.events, data.event_types))
        prediction = float(fitted.predict([features])[0])
    if not math.isfinite(prediction):
        raise ValueError("Model returned a non-finite forecast.")
    return prediction


def _score(pairs: list[tuple[Decimal, Decimal]]) -> dict:
    result = score_forecasts(pairs)
    if result is None or result.wape is None:
        raise ValueError("WAPE is unavailable for the selected target weeks.")
    return {
        "weeks": result.pairs, "wape": str(result.wape),
        "mae": str(result.mae), "bias": str(result.bias),
    }


def _evaluate(model: str, params: dict, samples: list[tuple[IntakeWeek, TrainingData]]) -> dict:
    pairs = []
    for week, data in samples:
        if week.net_gbp is None:
            raise ValueError(f"Target week {week.start} is unavailable.")
        try:
            prediction = _predict(model, _fit(model, params, data), data, week.start)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            return {"error": f"{week.start}: {exc}"}
        pairs.append((Decimal(str(prediction)), week.net_gbp))
    return _score(pairs)


def _recursive(model: str, params: dict, data: TrainingData, starts: list[date]) -> list[float]:
    return _forecast_fitted(model, _fit(model, params, data), data, starts)


def _forecast_fitted(model: str, fitted, data: TrainingData, starts: list[date]) -> list[float]:
    label = MODELS.get(_base(model), model)
    model = _base(model)
    if model == "auto_arima":
        predictions = _auto_arima_forecast(fitted, data, starts)
    elif model == "sarimax":
        live_fit = isinstance(fitted, LiveSarimaFit)
        event_types = frozenset() if live_fit else data.event_types
        exog = [
            _sarimax_event_features(start, data.events, event_types)
            for start in starts
        ]
        scale = 1 if live_fit else data.scale
        fitted_model = fitted.model if isinstance(fitted, LiveSarimaFit) else fitted
        predictions = [
            0.0 if feature[0] else float(value) * scale
            for value, feature in zip(fitted_model.forecast(steps=len(starts), exog=exog), exog, strict=True)
        ]
    elif model == "arima":
        predictions = [float(value) * data.scale for value in fitted.forecast(steps=len(starts))]
    else:
        last_four = data.last_four[:]
        predictions = []
        for start in starts:
            current = TrainingData(
                data.features, data.targets, data.target_weeks, data.target_starts,
                data.series, data.scale, last_four, data.events, data.event_types, data.event_rows,
                data.series_starts, data.raw_series,
            )
            predicted = _predict(model, fitted, current, start)
            predictions.append(predicted)
            last_four = [*last_four[1:], predicted]
    if not all(math.isfinite(value) for value in predictions):
        raise ValueError(f"{label} returned a non-finite recursive forecast.")
    return predictions


def _year_end_backtest(weeks: list[IntakeWeek]) -> dict:
    by_start = {week.start: week for week in weeks}
    pairs: dict[str, list[tuple[Decimal, Decimal]]] = {
        "Previous week": [], "Four-week average": [], MODELS["gradient_boosting"]: [],
        MODELS["gradient_boosting_week"]: [], MODELS["gradient_boosting_seasonal"]: [],
    }
    excluded = []
    for year in range(2022, 2026):
        december = date(year, 12, 1)
        first = december - timedelta(days=december.weekday())
        starts = [first + timedelta(weeks=i) for i in range(5)]
        data = _training_data(weeks, first)
        if data is None:
            excluded.append(f"{year}: insufficient complete prior history")
            continue
        previous = [data.last_four[-1]] * len(starts)
        history = data.last_four[:]
        average = []
        for _ in starts:
            value = sum(history) / LOOKBACK
            average.append(value)
            history = [*history[1:], value]
        forecasts = {"Previous week": previous, "Four-week average": average}
        for model in ("gradient_boosting", "gradient_boosting_week", "gradient_boosting_seasonal"):
            forecasts[MODELS[model]] = _recursive(model, CANDIDATES[model][0], data, starts)
        for i, start in enumerate(starts):
            week = by_start.get(start)
            if week is None or not _usable(week) or week.net_gbp is None:
                excluded.append(f"{start.isoformat()}: actual unavailable or flagged")
                continue
            for label, values in forecasts.items():
                pairs[label].append((Decimal(str(values[i])), week.net_gbp))
    return {
        "scores": [{"model": label, **_score(values)} for label, values in pairs.items()] if pairs["Previous week"] else [],
        "excluded": excluded,
    }


def tune_and_forecast(
    weeks: list[IntakeWeek], captured_on: date,
    shutdown_periods: tuple[tuple[date, date], ...] = (),
    *, events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
) -> dict:
    """Tune before July, compare on July-November, then forecast five weeks."""
    if captured_on != date(2026, 12, 1):
        raise ValueError("This December experiment requires an extract captured on 1 December 2026.")
    if not weeks or any(later.start <= earlier.start for earlier, later in zip(weeks, weeks[1:])):
        raise ValueError("Completed extract weeks must be in strictly chronological order.")
    if any(week.start.weekday() != 0 for week in weeks):
        raise ValueError("Experiment week starts must be Mondays.")
    if any(start > end for start, end in shutdown_periods):
        raise ValueError("A shutdown start date must not be after its end date.")
    if not event_types.issubset({"shutdown", "promotion"}):
        raise ValueError("Choose valid business event features.")
    if weeks[-1].start != FORECAST_START - timedelta(weeks=1):
        raise ValueError("The extract does not cover the last completed week before the forecast.")

    validation, test = [], []
    excluded = []
    for week in weeks:
        if not VALIDATION_START <= week.start < FORECAST_START:
            continue
        data = _training_data(weeks, week.start, events, event_types) if _usable(week) else None
        if data is None:
            excluded.append(week.start.isoformat())
            continue
        (validation if week.start < TEST_START else test).append((week, data))
    if not validation or not test:
        raise ValueError("Not enough usable weeks for both tuning and the reserved comparison.")
    forecast_data = _training_data(weeks, FORECAST_START, events, event_types)
    if forecast_data is None:
        raise ValueError("The forecast needs four consecutive complete, unflagged prior weeks and sufficient training.")

    if event_types:
        for event_type in event_types:
            if not any(
                any(_event_features(start, events, frozenset({event_type})))
                for start in forecast_data.target_starts if start < TEST_START
            ):
                raise ValueError(
                    f"No recorded {event_type} overlaps usable pre-July 2026 training rows. "
                    "Add historical events or switch off this feature."
                )
    models = {key: label for key, label in MODELS.items() if key != "gradient_boosting_events" or event_types}
    selected = {}
    candidates = []
    tests = []
    for model, label in models.items():
        results = []
        for params in CANDIDATES[model]:
            score = _evaluate(model, params, validation)
            entry = {"settings": params, **score}
            results.append(entry)
        eligible = [entry for entry in results if "error" not in entry]
        if not eligible:
            details = "; ".join(entry["error"] for entry in results)
            raise ValueError(f"No {label} candidate completed validation: {details}")
        winner = min(eligible, key=lambda entry: Decimal(entry["wape"]))
        selected[model] = winner["settings"]
        candidates.append({"model": label, "results": results, "selected": winner["settings"]})
        default = CANDIDATES[model][0]
        for variant, params in (("Default", default), ("Tuned", winner["settings"])):
            tests.append({"model": label, "variant": variant, "settings": params, **_evaluate(model, params, test)})

    for label, fn in (
        ("Previous week", lambda data: data.last_four[-1]),
        ("Four-week average", lambda data: sum(data.last_four) / LOOKBACK),
    ):
        tests.append({
            "model": label, "variant": "Baseline",
            **_score([(Decimal(str(fn(data))), week.net_gbp) for week, data in test if week.net_gbp is not None]),
        })

    starts = [
        FORECAST_START + timedelta(weeks=i)
        for i in range((FORECAST_END - FORECAST_START).days // 7 + 1)
    ]
    predictions = {
        model: _recursive(model, selected[model], forecast_data, starts)
        for model in models
    }
    return {
        "validation_start": VALIDATION_START.isoformat(),
        "validation_end": (TEST_START - timedelta(days=1)).isoformat(),
        "test_start": TEST_START.isoformat(),
        "test_end": (FORECAST_START - timedelta(days=1)).isoformat(),
        "validation_weeks": len(validation), "test_weeks": len(test),
        "excluded_weeks": excluded, "candidates": candidates, "test": tests,
        "event_types": sorted(event_types), "events": list(events),
        "shutdown_periods": [
            {"start": start.isoformat(), "end": end.isoformat()} for start, end in shutdown_periods
        ],
        "year_end_backtest": _year_end_backtest(weeks),
        "forecast_training_rows": len(forecast_data.targets),
        "forecasts": [{
            "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
            "shutdown": any(start <= end and start + timedelta(days=6) >= begin
                            for begin, end in shutdown_periods),
            "events": [
                {"name": event["name"], "event_type": event["event_type"], "scope": event["scope"],
                 "scope_label": event["scope_label"]}
                for event in events
                if date.fromisoformat(event["start"]) <= start + timedelta(days=6)
                and date.fromisoformat(event["end"]) >= start
            ],
            "predictions": {model: str(values[i]) for model, values in predictions.items()},
        } for i, start in enumerate(starts)],
    }
