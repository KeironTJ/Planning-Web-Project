"""Prior-only rolling forecasts with parameter selection before each evaluation year."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from app.forecasting.evaluation_diagnostics import future_ranges
from app.forecasting.tuning_config import (
    COMBINED_PARTNER_MODELS, RollingSettings, base_model, combined_partner_candidates, in_review_period,
)
from app.forecasting.customer_forecasting import (
    CustomerSeries, GroupSeries, build_customer_series, build_group_series, build_scoped_weeks,
)
from app.forecasting.weekly_intake import IntakeWeek, financial_year, financial_year_start, score_forecasts
from scripts.weekly_model_tuning import (
    LOOKBACK, TrainingData, _event_features, _fit, _forecast_fitted, _recursive, _training_data, _usable,
)


BASELINES = {
    "previous_week": "Previous week", "four_week_mean": "Four-week average",
    "seasonal_naive": "Same financial week last year",
}
# Trailing windows for recent year-on-year growth, and growth-adjusted weights for the combined forecast.
GROWTH_WINDOWS = (13, 26, 52)
COMBINATION_WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
GROWTH_LIMITS = (0.5, 2.0)


@dataclass
class Origin:
    start: date
    data: TrainingData
    targets: list[IntakeWeek]
    seasonal: list[float]
    growth: dict[int, float] = field(default_factory=dict)


@dataclass
class Fold:
    year: int
    tuning: list[Origin]
    evaluation: list[Origin]


@dataclass
class EvaluationPlan:
    folds: list[Fold]
    excluded: list[dict]
    fit_count: int
    forecast_data: TrainingData
    forecast_start: date
    warnings: list[str]
    customers: CustomerSeries | None = None
    groups: GroupSeries | None = None
    split: dict | None = None


def _monday_on_or_after(day: date) -> date:
    return day + timedelta(days=(-day.weekday()) % 7)


def _prior_financial_week(start: date) -> date:
    year = financial_year(start)
    number = (start - financial_year_start(year)).days // 7
    return financial_year_start(year - 1) + timedelta(weeks=number)


def _earliest(config: RollingSettings, origin: date) -> date:
    if config.window == "fixed":
        return max(config.training_start, origin - timedelta(weeks=config.window_weeks))
    return config.training_start


def _data(
    weeks: list[IntakeWeek], origin: date, config: RollingSettings,
    events: tuple[dict, ...], event_types: frozenset[str],
) -> TrainingData | None:
    earliest = _earliest(config, origin)
    return _training_data([week for week in weeks if earliest <= week.start < origin], origin, events, event_types)


def _last_year(by_start: dict[date, IntakeWeek], start: date, earliest: date) -> float | None:
    """Same financial week last year, or None when it is absent, unusable or outside the training window."""
    previous = _prior_financial_week(start)
    week = by_start.get(previous)
    if previous >= financial_year_start(financial_year(start)) or previous < earliest or week is None or not _usable(week):
        return None
    return float(week.net_gbp)


def _growth_factors(by_start: dict[date, IntakeWeek], origin: date, earliest: date) -> dict[int, float]:
    """Recent weeks' total over the same financial weeks a year earlier, using only weeks before the origin.

    Falls back to no growth (1.0) when fewer than half the window's week pairs are usable, and is
    bounded so one disrupted period cannot double or halve the forecast.
    """
    result = {}
    for window in GROWTH_WINDOWS:
        current = previous = 0.0
        pairs = 0
        for step in range(1, window + 1):
            start = origin - timedelta(weeks=step)
            week = by_start.get(start)
            last = _last_year(by_start, start, earliest)
            if start < earliest or week is None or not _usable(week) or last is None:
                continue
            current += float(week.net_gbp)
            previous += last
            pairs += 1
        factor = current / previous if pairs >= window // 2 and previous > 0 else 1.0
        result[window] = min(max(factor, GROWTH_LIMITS[0]), GROWTH_LIMITS[1])
    return result


def prepare_evaluation(
    weeks: list[IntakeWeek], captured_on: date, config: RollingSettings,
    events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
    *, customer_rows: list[dict] | None = None, period: tuple[date, date] | None = None,
) -> EvaluationPlan:
    """Preflight dates, common targets, event support and work before queuing any fits."""
    if not weeks or any(a.start >= b.start for a, b in zip(weeks, weeks[1:])):
        raise ValueError("Extract weeks must be in strictly chronological order.")
    if any(week.partial or week.start.weekday() != 0 for week in weeks):
        raise ValueError("Use completed Monday-starting extract weeks.")
    if config.evaluation_end >= captured_on or config.evaluation_end > weeks[-1].start + timedelta(days=6):
        raise ValueError("Evaluation must end within the extract's completed weeks, before capture.")
    if not event_types.issubset({"shutdown", "promotion"}):
        raise ValueError("Choose valid event types.")
    included_models = [
        model for model in config.models
        if model not in ("sarimax", "gradient_boosting_live") or model in config.included_methods
    ]
    bases = {base_model(model) for model in included_models}
    if "gradient_boosting_events" in bases and not event_types:
        raise ValueError("Select at least one event type for business-event boosting.")
    if event_types and not {"gradient_boosting_events", "sarimax", "auto_arima"}.intersection(bases):
        raise ValueError("Select SARIMAX, Auto ARIMA or the business-event boosting model to use event features.")
    by_start = {week.start: week for week in weeks}
    excluded = []
    origins = []
    first = _monday_on_or_after(config.tuning_start)
    if first < weeks[0].start:
        raise ValueError("The first tuning origin must be within the extract's history.")
    for offset in range(0, (config.evaluation_end - first).days // 7 + 1, config.retrain_every):
        start = first + timedelta(weeks=offset)
        data = _data(weeks, start, config, events, event_types)
        if data is None:
            excluded.append({"origin": start.isoformat(), "reason": "Insufficient usable prior training or four consecutive lags"})
            continue
        targets, seasonal = [], []
        for step in range(config.horizon):
            target_start = start + timedelta(weeks=step)
            if target_start > config.evaluation_end:
                break
            week = by_start.get(target_start)
            if week is None or not _usable(week):
                excluded.append({"origin": start.isoformat(), "target": target_start.isoformat(),
                                 "reason": "Target actual unavailable or quality-flagged"})
                continue
            year = financial_year(target_start)
            previous = _prior_financial_week(target_start)
            prior_week = by_start.get(previous)
            if (
                previous >= financial_year_start(year) or previous >= start
                or previous < config.training_start
                or (config.window == "fixed" and previous < start - timedelta(weeks=config.window_weeks))
                or prior_week is None or not _usable(prior_week) or prior_week.net_gbp is None
            ):
                excluded.append({"origin": start.isoformat(), "target": target_start.isoformat(),
                                 "reason": "Same-financial-week-last-year actual unavailable within prior training window"})
                continue
            targets.append(week)
            seasonal.append(float(prior_week.net_gbp))
        if targets:
            origins.append(Origin(start, data, targets, seasonal, _growth_factors(by_start, start, _earliest(config, start))))
    folds = []
    for year in range(config.evaluation_start.year, config.evaluation_end.year + 1):
        fold_start = max(date(year, 1, 1), config.evaluation_start)
        evaluation = [
            origin for origin in origins
            if fold_start <= origin.start <= config.evaluation_end and origin.start.year == year
        ]
        # A horizon must finish before the fold starts, even if some actuals were excluded.
        tuning = [
            origin for origin in origins
            if origin.start + timedelta(weeks=config.horizon - 1) < fold_start
        ]
        if tuning:
            stride = max(
                1, (config.tuning_retrain_every + config.retrain_every - 1) // config.retrain_every,
            )
            selected = tuning[::stride]
            if selected[-1] != tuning[-1]:
                selected.append(tuning[-1])
            tuning = selected
        if not evaluation:
            excluded.append({
                "origin": fold_start.isoformat(),
                "reason": f"{year}: no common evaluation origins within the configured dates and cadence",
            })
            continue
        if not tuning:
            raise ValueError(f"{year}: no usable earlier tuning origins. Move tuning earlier or evaluation later.")
        for event_type in event_types:
            if not any(
                any(_event_features(start, events, frozenset({event_type})))
                for origin in tuning for start in origin.data.target_starts
            ):
                raise ValueError(
                    f"{year}: no recorded {event_type} overlaps usable training rows before parameter selection. "
                    "Add historical events or explicitly switch off this feature."
                )
        folds.append(Fold(year, tuning, evaluation))
    if not folds:
        raise ValueError("No common evaluation targets. Check coverage, dates and the seasonal baseline.")
    customers, groups, split = None, None, None
    if config.segmentation_model:
        if customer_rows is None:
            raise ValueError("Customer/group total models require captured observations.")
        if "customers" in config.aggregation_levels:
            customers = build_customer_series(customer_rows, weeks, captured_on, config, period)
        if "customer_group" in config.aggregation_levels:
            groups = build_group_series(customer_rows, weeks, captured_on, config, period)
    if config.split_customers:
        if customer_rows is None:
            raise ValueError("A split forecast requires captured customer observations.")
        selected, share = build_scoped_weeks(
            customer_rows, weeks, captured_on, "customers", config.split_customers, period,
        )
        remainder = [
            replace(week, net_gbp=None if week.net_gbp is None else week.net_gbp - part.net_gbp)
            for week, part in zip(weeks, selected, strict=True)
        ]
        split = {"selected": selected, "remainder": remainder, "share": share}
    # Conservative upper bound: assumes no reuse of identical candidate/default fits.
    fits = sum(
        len(config.candidates(model)) * len(fold.tuning) + 2 * len(fold.evaluation)
        for fold in folds for model in included_models
    ) + len(included_models)
    if "combined" in config.included_methods:
        fits += sum(
            sum(len(combined_partner_candidates(model)) * len(fold.tuning) for model in COMBINED_PARTNER_MODELS)
            + len(fold.evaluation)
            for fold in folds
        ) + 1
    for components in (customers, groups):
        if components is None:
            continue
        fits += len(components.weeks) * (sum(
            len(config.candidates(config.segmentation_model)) * len(fold.tuning) + len(fold.evaluation)
            for fold in folds
        ) + 1)
    if split:
        # The rest-of-business learned partner reuses each fold's company-selected settings: one fit per origin.
        fits += sum(len(fold.tuning) + len(fold.evaluation) for fold in folds) + 1
    if fits > config.fit_budget:
        streams = "; ".join(
            f"{len(components.weeks)} {label} streams"
            for label, components in (("customer", customers), ("group", groups)) if components is not None
        )
        raise ValueError(
            f"This configuration needs up to {fits:,} fits, above your {config.fit_budget:,} fit budget"
            f"{f' ({streams}, each tuned separately)' if streams else ''}. "
            "Reduce candidate lists or the customer limit, increase the retraining interval, "
            "shorten evaluation or raise the budget."
        )
    forecast_start = weeks[-1].start + timedelta(weeks=1)
    forecast_data = _data(weeks, forecast_start, config, events, event_types)
    if forecast_data is None:
        raise ValueError("The next forecast needs four consecutive usable recent weeks and sufficient training.")
    warnings = [
        "Retrospective single-snapshot development evidence, not an untouched holdout or historical as-of test.",
        f"Parameter selection samples tuning origins about every {config.tuning_retrain_every} weeks; "
        f"evaluation origins are generated every {config.retrain_every} weeks. "
        "The final eligible tuning origin is retained before each evaluation fold.",
        "Recorded event inputs are hindsight-informed; no event recorded does not establish that none occurred.",
        "Targets use the same eligibility for all methods, including the seasonal baseline. Missing values are never filled.",
        "Last year + recent growth scales the same financial week last year by recent weeks' year-on-year ratio "
        "(13, 26 or 52 weeks, bounded 0.5-2.0). The window, and the combined forecast's weight and learned partner, "
        "are chosen on each fold's earlier tuning blocks only.",
    ]
    if config.horizon > config.retrain_every:
        warnings.append("Forecast horizons overlap: aggregate metrics count origin-target pairs, not unique weeks.")
    if config.retrain_every > config.horizon:
        warnings.append("Retraining interval exceeds horizon: weeks between forecast blocks are intentionally not evaluated.")
    if any(not any(
        any(_event_features(week.start, events, frozenset({"shutdown"}))) for origin in fold.evaluation for week in origin.targets
    ) for fold in folds):
        warnings.append("Some evaluation years have no recorded shutdown targets; see the breakdown sample counts.")
    shutdown_targets = {
        week.start for fold in folds for origin in fold.evaluation for week in origin.targets
        if any(_event_features(week.start, events, frozenset({"shutdown"})))
    }
    warnings.append(
        f"Recorded-shutdown comparison covers {len(shutdown_targets)} unique eligible target weeks. "
        "Review sample size and exclusions before drawing conclusions about event effects."
    )
    if event_types:
        cold = sum(
            not any(any(row) for row in (origin.data.event_rows or []))
            for fold in folds for origin in fold.tuning
        )
        if cold:
            warnings.append(f"{cold} tuning origins have no selected event examples in their prior training; "
                            "those fits cannot learn an event effect.")
    if customers:
        warnings.extend([
            "Customer identities are frozen using only usable history before the first tuning origin; "
            "they may differ from today's largest customers. New and unattributed customers remain in the remainder.",
            "Customer targets are recorded contributions: absent attributed value is zero only in an observed company week. "
            "Missing company weeks stay missing; historical source coverage is still unverified.",
            "Per-stream parameters are selected on earlier MAE, which remains defined for all-zero customer targets. "
            "Aggregate accuracy is scored from summed forecasts, never averaged customer WAPEs.",
            "Summed previous-week, four-week-mean and seasonal-naive customer baselines reproduce their company-wide "
            "counterparts; segmentation benefits must come from the separate learned forecasts.",
        ])
    if groups:
        warnings.append(
            "Group models use captured Epicor labels, not verified historical Planning memberships. "
            "Groups are frozen before tuning; new and unattributed groups remain in the remainder."
        )
    if customers or groups:
        warnings.append(
            "Customer/group total models are event-free and tune each stream on earlier MAE. "
            "Their scores use summed predictions on the same company targets, not averages of stream WAPEs."
        )
    if split:
        warnings.append(
            f"Split forecast: customers {', '.join(config.split_customers)} are forecast from their own same financial "
            "week last year (optionally scaled by their own recent growth), so a recurring sale is carried forward. "
            "The rest of the business blends its own growth-adjusted last year with the company-selected learned model "
            "refitted on rest-of-business history. Each part is chosen on earlier tuning MAE and scored on the summed total."
        )
    return EvaluationPlan(folds, excluded, fits, forecast_data, forecast_start, warnings, customers, groups, split)


def _metrics(rows: list[dict]) -> dict:
    if not rows:
        return {"pairs": 0, "weeks": 0, "wape": None, "mae": None, "bias": None}
    score = score_forecasts([(Decimal(row["prediction"]), Decimal(row["actual"])) for row in rows])
    if score is None:
        raise ValueError("No forecast pairs could be scored.")
    return {
        "pairs": score.pairs, "weeks": len({row["target"] for row in rows}),
        "wape": str(score.wape) if score.wape is not None else None,
        "mae": str(score.mae), "bias": str(score.bias),
    }


def _predictions(model: str, params: dict, origins: list[Origin], horizon: int) -> list[dict]:
    result = []
    for origin in origins:
        starts = [origin.start + timedelta(weeks=i) for i in range(horizon)]
        factor = origin.growth[params["growth_weeks"]] if model == "seasonal_growth" else 1.0
        if model in ("seasonal_naive", "seasonal_growth"):
            values = None
        elif model in BASELINES:
            previous = origin.data.last_four[-1]
            history = origin.data.last_four[:]
            values = []
            for _ in starts:
                value = previous if model == "previous_week" else sum(history) / LOOKBACK
                values.append(value)
                history = [*history[1:], value]
        else:
            values = _recursive(model, params, origin.data, starts)
        for week, seasonal in zip(origin.targets, origin.seasonal):
            if week.net_gbp is None:
                raise ValueError("An eligible target lost its actual.")
            value = seasonal * factor if values is None else values[(week.start - origin.start).days // 7]
            result.append({
                "origin": origin.start.isoformat(), "target": week.start.isoformat(),
                "lead": (week.start - origin.start).days // 7 + 1,
                "actual": str(week.net_gbp), "prediction": str(value),
            })
    return result


def _customer_origins(
    origins: list[Origin], weeks: list[IntakeWeek], config: RollingSettings,
) -> dict[date, Origin]:
    by_start = {week.start: week for week in weeks}
    result = {}
    for origin in origins:
        if origin.start in result:
            continue
        data = _data(weeks, origin.start, config, (), frozenset())
        if data is None:
            raise ValueError(f"Customer history does not preserve common training eligibility at {origin.start}.")
        targets = [by_start[week.start] for week in origin.targets]
        seasonal = []
        for week in targets:
            prior = by_start[_prior_financial_week(week.start)]
            if prior.net_gbp is None:
                raise ValueError("An eligible customer seasonal baseline lost its prior actual.")
            seasonal.append(float(prior.net_gbp))
        result[origin.start] = Origin(origin.start, data, targets, seasonal)
    return result


def _sum_customer_predictions(rows: list[dict], expected_streams: int) -> list[dict]:
    grouped = {}
    for row in rows:
        key = (row["origin"], row["target"], row["lead"])
        entry = grouped.setdefault(key, {"parts": set(), "actual": Decimal(0), "prediction": Decimal(0)})
        if row["stream"] in entry["parts"]:
            raise ValueError("Duplicate customer forecast component.")
        entry["parts"].add(row["stream"])
        entry["actual"] += Decimal(row["actual"])
        entry["prediction"] += Decimal(row["prediction"])
    if any(len(entry["parts"]) != expected_streams for entry in grouped.values()):
        raise ValueError("An aggregate customer forecast is missing a component.")
    return [{
        "origin": origin, "target": target, "lead": lead,
        "actual": str(entry["actual"]), "prediction": str(entry["prediction"]),
    } for (origin, target, lead), entry in grouped.items()]


def _compare_components(
    plan: EvaluationPlan, config: RollingSettings, components: CustomerSeries | GroupSeries, aggregate_model: str,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict:
    all_origins = [origin for fold in plan.folds for origin in fold.tuning + fold.evaluation]
    included_baselines = tuple(
        model for model in BASELINES if model == "seasonal_naive" or model in config.included_methods
    )
    selections, component_rows, future, errors = [], [], {}, []
    starts = [plan.forecast_start + timedelta(weeks=i) for i in range(config.horizon)]
    for index, (stream, weeks) in enumerate(components.weeks.items(), start=1):
        if progress is not None:
            label = "Customer build" if aggregate_model == "customer_sum" else "Customer-group build"
            progress(f"{label}: fitting stream {index} of {len(components.weeks)}", 0, 0)
        mapped = _customer_origins(all_origins, weeks, config)
        latest = None
        for fold in plan.folds:
            tuning = [mapped[origin.start] for origin in fold.tuning]
            evaluation = [mapped[origin.start] for origin in fold.evaluation]
            candidates = []
            for params in config.candidates(config.segmentation_model):
                try:
                    score = _metrics(_predictions(config.segmentation_model, params, tuning, config.horizon))
                    candidates.append({"settings": params, **score})
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                    candidates.append({"settings": params, "error": str(exc)})
            eligible = [entry for entry in candidates if "error" not in entry]
            if not eligible:
                raise ValueError(f"{fold.year} {stream}: no component model candidate completed: {candidates}")
            winner = min(eligible, key=lambda entry: Decimal(entry["mae"]))
            latest = winner["settings"]
            selections.append({
                "year": fold.year, "stream": stream, "selected": latest, "metric": "mae",
                "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
                "candidates": candidates,
            })
            for model in included_baselines:
                predictions = _predictions(model, {}, evaluation, config.horizon)
                component_rows.extend({**row, "stream": stream, "model": model} for row in predictions)
            try:
                predictions = _predictions(config.segmentation_model, latest, evaluation, config.horizon)
                component_rows.extend({**row, "stream": stream, "model": config.segmentation_model} for row in predictions)
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                errors.append({
                    "year": fold.year, "model": aggregate_model, "variant": "Tuned",
                    "error": f"{stream}: {exc}",
                })
        data = _data(weeks, plan.forecast_start, config, (), frozenset())
        if data is None or latest is None:
            raise ValueError(f"{stream}: next component forecast history/settings are unavailable.")
        try:
            future[stream] = [str(value) for value in _recursive(config.segmentation_model, latest, data, starts)]
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"model": aggregate_model, "variant": "Future forecast", "error": f"{stream}: {exc}"})
    learned = [row for row in component_rows if row["model"] == config.segmentation_model]
    comparison_failed = any(entry["variant"] == "Tuned" for entry in errors)
    aggregate = [] if comparison_failed else _sum_customer_predictions(learned, len(components.weeks))
    if comparison_failed:
        component_rows = [row for row in component_rows if row["model"] != config.segmentation_model]
    scores = []
    for stream in components.weeks:
        for model in (*included_baselines, config.segmentation_model):
            sample = [row for row in component_rows if row["stream"] == stream and row["model"] == model]
            if model == config.segmentation_model and comparison_failed:
                continue
            for group in ["Overall"] + sorted({row["target"][:4] for row in sample}):
                scores.append({
                    "stream": stream, "model": model, "group": group,
                    **_metrics([row for row in sample if group == "Overall" or row["target"][:4] == group]),
                })
    summed_forecasts = None
    if len(future) == len(components.weeks):
        summed_forecasts = [
            sum((Decimal(values[index]) for values in future.values()), Decimal(0))
            for index in range(config.horizon)
        ]
    return {
        "ranking": components.ranking, "model": config.segmentation_model,
        "streams": list(components.weeks), "selections": selections, "scores": scores,
        "predictions": component_rows, "aggregate": aggregate, "future": future,
        "summed_forecasts": summed_forecasts, "errors": errors,
    }


def _combine(growth: list[dict], partner: list[dict], weight: float) -> list[dict]:
    result = []
    for left, right in zip(growth, partner, strict=True):
        if (left["origin"], left["target"]) != (right["origin"], right["target"]):
            raise ValueError("Combined forecast components do not cover the same targets.")
        value = weight * float(left["prediction"]) + (1 - weight) * float(right["prediction"])
        result.append({**left, "prediction": str(value)})
    return result


def _select(candidates: list[dict], metric: str) -> dict:
    eligible = [candidate for candidate in candidates if candidate[metric] is not None]
    if not eligible:
        raise ValueError(f"{metric.upper()} is undefined for the tuning actuals.")
    return min(eligible, key=lambda candidate: Decimal(candidate[metric]))


def _derived_methods(
    fold: Fold, config: RollingSettings, selections: list, rows: list, errors: list,
    progress: Callable[[str], None],
) -> dict:
    """Growth-adjusted last year and its combination with a learned model, chosen on earlier blocks only."""
    tuning_window = {
        "tuning_first": fold.tuning[0].start.isoformat(),
        "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
    }
    if not {"seasonal_growth", "combined"}.intersection(config.included_methods):
        return {"growth_weeks": None, "partner": None, "weight": None}
    growth_candidates, growth_tuning = [], {}
    for window in GROWTH_WINDOWS:
        params = {"growth_weeks": window}
        growth_tuning[window] = _predictions("seasonal_growth", params, fold.tuning, config.horizon)
        growth_candidates.append({"settings": params, **_metrics(growth_tuning[window])})
    growth = _select(growth_candidates, config.metric)["settings"]
    selections.append({"year": fold.year, "model": "seasonal_growth", "selected": growth,
                       **tuning_window, "candidates": growth_candidates})
    growth_evaluation = _predictions("seasonal_growth", growth, fold.evaluation, config.horizon)
    if "seasonal_growth" in config.included_methods:
        rows.extend({**row, "model": "seasonal_growth", "variant": "Tuned"} for row in growth_evaluation)
    result = {"growth_weeks": growth["growth_weeks"], "partner": None, "partner_settings": None, "weight": None}
    if "combined" not in config.included_methods:
        return result
    partner_candidates = []
    partner_tuning = {}
    for model in COMBINED_PARTNER_MODELS:
        progress(f"Combined: testing {config.label(model)} as a partner")
        for params in combined_partner_candidates(model):
            try:
                predictions = _predictions(model, params, fold.tuning, config.horizon)
                score = _metrics(predictions)
                if score[config.metric] is None:
                    raise ValueError(f"{config.metric.upper()} is undefined for the tuning actuals.")
                partner_candidates.append({"model": model, "settings": params, **score})
                partner_tuning[(model, str(params))] = predictions
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                partner_candidates.append({"model": model, "settings": params, "error": str(exc)})
    eligible_partners = [candidate for candidate in partner_candidates if "error" not in candidate]
    if not eligible_partners:
        errors.append({
            "year": fold.year, "model": "combined", "variant": "Tuned",
            "error": "No candidate in the fixed Combined partner pool completed.",
        })
        return result
    selected_partner = min(eligible_partners, key=lambda candidate: Decimal(candidate[config.metric]))
    partner = selected_partner["model"]
    partner_settings = selected_partner["settings"]
    selected_partner_tuning = partner_tuning[(partner, str(partner_settings))]
    progress(f"Combined: evaluating the blend with {config.label(partner)}")
    try:
        partner_evaluation = _predictions(partner, partner_settings, fold.evaluation, config.horizon)
    except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
        errors.append({"year": fold.year, "model": "combined", "variant": "Tuned", "error": str(exc)})
        return result
    selections.append({
        "year": fold.year, "model": "combined_partner",
        "selected": {"model": partner, "settings": partner_settings},
        **tuning_window, "candidates": partner_candidates,
    })
    weight_candidates = []
    for weight in COMBINATION_WEIGHTS:
        score = _metrics(_combine(growth_tuning[growth["growth_weeks"]], selected_partner_tuning, weight))
        weight_candidates.append({"settings": {"growth_weight": weight}, **score})
    weight = _select(weight_candidates, config.metric)["settings"]["growth_weight"]
    selections.append({
        "year": fold.year, "model": "combined",
        "selected": {
            "growth_weight": weight, "partner": partner,
            "partner_settings": partner_settings, "growth_weeks": growth["growth_weeks"],
        },
        **tuning_window, "candidates": weight_candidates,
    })
    rows.extend(
        {**row, "model": "combined", "variant": "Tuned"}
        for row in _combine(growth_evaluation, partner_evaluation, weight)
    )
    return {**result, "partner": partner, "partner_settings": partner_settings, "weight": weight}


def _stream_origins(
    origins: list[Origin], weeks: list[IntakeWeek], config: RollingSettings,
    events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
) -> list[Origin]:
    """Company origins mapped onto a part of the business, with that part's own last year and growth."""
    by_start = {week.start: week for week in weeks}
    result = []
    for origin in origins:
        data = _data(weeks, origin.start, config, events, event_types)
        if data is None:
            raise ValueError(f"Split history does not preserve common training eligibility at {origin.start}.")
        targets = [by_start[week.start] for week in origin.targets]
        seasonal = []
        for week in targets:
            prior = by_start[_prior_financial_week(week.start)]
            if prior.net_gbp is None:
                raise ValueError("An eligible split seasonal baseline lost its prior actual.")
            seasonal.append(float(prior.net_gbp))
        growth = _growth_factors(by_start, origin.start, _earliest(config, origin.start))
        result.append(Origin(origin.start, data, targets, seasonal, growth))
    return result


def _scaled_last_year(origins: list[Origin], growth_weeks: int, horizon: int) -> list[dict]:
    if not growth_weeks:
        return _predictions("seasonal_naive", {}, origins, horizon)
    return _predictions("seasonal_growth", {"growth_weeks": growth_weeks}, origins, horizon)


def _split_method(
    plan: EvaluationPlan, fold: Fold, config: RollingSettings, events: tuple[dict, ...],
    event_types: frozenset[str], partner: str | None, partner_settings: dict | None,
    selections: list, rows: list, errors: list,
) -> dict | None:
    """Selected customers from their own last year; the rest blends its own growth-adjusted last year with a learned model."""
    tuning_window = {
        "tuning_first": fold.tuning[0].start.isoformat(),
        "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
    }
    parts, chosen = {}, {}
    for stream in ("selected", "remainder"):
        stream_events = (events, event_types) if stream == "remainder" else ((), frozenset())
        try:
            tuning = _stream_origins(fold.tuning, plan.split[stream], config, *stream_events)
            evaluation = _stream_origins(fold.evaluation, plan.split[stream], config, *stream_events)
            growth_rows, candidates = {}, []
            for window in (0, *GROWTH_WINDOWS):
                growth_rows[window] = _scaled_last_year(tuning, window, config.horizon)
                candidates.append({"settings": {"growth_weeks": window}, **_metrics(growth_rows[window])})
            growth = _select(candidates, "mae")["settings"]["growth_weeks"]
            settings = {"growth_weeks": growth}
            prediction = _scaled_last_year(evaluation, growth, config.horizon)
            if stream == "remainder" and partner:
                learned_tuning = _predictions(partner, partner_settings, tuning, config.horizon)
                weights = []
                for weight in COMBINATION_WEIGHTS:
                    score = _metrics(_combine(growth_rows[growth], learned_tuning, weight))
                    weights.append({"settings": {"growth_weight": weight}, **score})
                weight = _select(weights, "mae")["settings"]["growth_weight"]
                candidates.extend(weights)
                settings.update({"growth_weight": weight, "partner": partner, "partner_settings": partner_settings})
                if weight < 1:
                    learned = _predictions(partner, partner_settings, evaluation, config.horizon)
                    prediction = _combine(prediction, learned, weight)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"year": fold.year, "model": "split", "variant": "Tuned", "error": f"{stream}: {exc}"})
            return None
        selections.append({
            "year": fold.year, "model": "split", "stream": stream, "selected": settings, "metric": "mae",
            **tuning_window, "candidates": candidates,
        })
        parts[stream] = prediction
        chosen[stream] = settings
    summed = _sum_customer_predictions(
        [{**row, "stream": stream} for stream, predictions in parts.items() for row in predictions], len(parts),
    )
    actuals = {
        (origin.start.isoformat(), week.start.isoformat()): week.net_gbp
        for origin in fold.evaluation for week in origin.targets
    }
    if len(summed) != len(actuals) or any(
        Decimal(row["actual"]) != actuals.get((row["origin"], row["target"])) for row in summed
    ):
        raise ValueError("Split forecast parts do not reconcile to the company comparison targets.")
    rows.extend({**row, "model": "split", "variant": "Tuned"} for row in summed)
    return chosen


def _split_future(
    plan: EvaluationPlan, config: RollingSettings, events: tuple[dict, ...], event_types: frozenset[str],
    chosen: dict, starts: list[date],
) -> list[float | None]:
    totals = [0.0] * len(starts)
    for stream, settings in chosen.items():
        weeks = plan.split[stream]
        by_start = {week.start: week for week in weeks}
        earliest = _earliest(config, plan.forecast_start)
        factor = 1.0
        if settings["growth_weeks"]:
            factor = _growth_factors(by_start, plan.forecast_start, earliest)[settings["growth_weeks"]]
        values = [
            None if value is None else value * factor
            for value in (_last_year(by_start, start, earliest) for start in starts)
        ]
        if settings.get("partner") and settings["growth_weight"] < 1:
            data = _data(weeks, plan.forecast_start, config, events, event_types)
            if data is None:
                raise ValueError("Rest-of-business forecast history is unavailable.")
            learned = _recursive(settings["partner"], settings["partner_settings"], data, starts)
            weight = settings["growth_weight"]
            values = [
                None if value is None else weight * value + (1 - weight) * float(model)
                for value, model in zip(values, learned)
            ]
        totals = [None if total is None or value is None else total + value for total, value in zip(totals, values)]
    return totals


def run_evaluation(
    weeks: list[IntakeWeek], captured_on: date, config: RollingSettings,
    events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
    *, customer_rows: list[dict] | None = None, period: tuple[date, date] | None = None,
    progress: Callable[[str, int, int], None] | None = None,
) -> dict:
    plan = prepare_evaluation(
        weeks, captured_on, config, events, event_types, customer_rows=customer_rows, period=period,
    )
    selections, rows, forecasts, errors = [], [], {}, []
    latest = {}
    derived = {}
    split_choice = None
    for completed, fold in enumerate(plan.folds):
        def report(step: str) -> None:
            if progress is not None:
                progress(f"FY {fold.year}: {step}", completed, len(plan.folds))

        tuned_tuning, tuned_evaluation, tuned_scores = {}, {}, {}
        for model in config.models:
            if model in ("sarimax", "gradient_boosting_live") and model not in config.included_methods:
                continue
            candidates = []
            candidate_predictions = {}
            settings_grid = config.candidates(model)
            for index, params in enumerate(settings_grid, 1):
                report(f"Tuning {config.label(model)} (candidate {index} of {len(settings_grid)})")
                try:
                    predictions = _predictions(model, params, fold.tuning, config.horizon)
                    score = _metrics(predictions)
                    if score[config.metric] is None:
                        raise ValueError(f"{config.metric.upper()} is undefined for the tuning actuals.")
                    candidates.append({"settings": params, **score})
                    candidate_predictions[str(params)] = predictions
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                    candidates.append({"settings": params, "error": str(exc)})
            eligible = [candidate for candidate in candidates if "error" not in candidate]
            if not eligible:
                raise ValueError(f"{fold.year}: no {config.label(model)} candidate completed: {candidates}")
            winner = min(eligible, key=lambda candidate: Decimal(candidate[config.metric]))
            latest[model] = winner["settings"]
            tuned_tuning[model] = candidate_predictions[str(winner["settings"])]
            tuned_scores[model] = Decimal(winner[config.metric])
            selections.append({
                "year": fold.year, "model": model, "selected": winner["settings"],
                "tuning_first": fold.tuning[0].start.isoformat(),
                "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
                "candidates": candidates,
            })
            report(f"Evaluating {config.label(model)} on held-out weeks")
            variants = (("Default", settings_grid[0]), ("Tuned", winner["settings"]))
            prediction_cache = {}
            for variant, params in variants:
                try:
                    key = str(params)
                    if key not in prediction_cache:
                        prediction_cache[key] = _predictions(model, params, fold.evaluation, config.horizon)
                    rows.extend({**row, "model": model, "variant": variant} for row in prediction_cache[key])
                    if variant == "Tuned":
                        tuned_evaluation[model] = prediction_cache[key]
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                    errors.append({"year": fold.year, "model": model, "variant": variant, "error": str(exc)})
        report("Comparing reference methods")
        for model in ("previous_week", "four_week_mean"):
            if model in config.included_methods:
                rows.extend(
                    {**row, "model": model, "variant": "Baseline"}
                    for row in _predictions(model, {}, fold.evaluation, config.horizon)
                )
        rows.extend(
            {**row, "model": "seasonal_naive", "variant": "Baseline"}
            for row in _predictions("seasonal_naive", {}, fold.evaluation, config.horizon)
        )
        derived = _derived_methods(fold, config, selections, rows, errors, report)
        if plan.split:
            partners = [model for model in tuned_scores if model in tuned_evaluation]
            partner = min(partners, key=lambda model: tuned_scores[model]) if partners else None
            report("Evaluating customer split")
            split_choice = _split_method(
                plan, fold, config, events, event_types, partner, latest.get(partner) if partner else None,
                selections, rows, errors,
            )
    component_results = {}
    for aggregate_model, components in (("customer_sum", plan.customers), ("customer_group_sum", plan.groups)):
        if components is None:
            continue
        component_result = _compare_components(plan, config, components, aggregate_model, progress)
        component_results[aggregate_model] = component_result
        errors.extend(component_result.pop("errors"))
        aggregate = component_result.pop("aggregate")
        reference = {
            (row["origin"], row["target"], row["lead"]): Decimal(row["actual"])
            for row in rows if row["model"] == "seasonal_naive"
        }
        for row in aggregate:
            key = (row["origin"], row["target"], row["lead"])
            if key not in reference or Decimal(row["actual"]) != reference[key]:
                raise ValueError(f"{aggregate_model}: summed actuals do not match company comparison targets.")
        if aggregate and len(aggregate) != len(reference):
            raise ValueError(f"{aggregate_model}: forecasts do not cover every company comparison target.")
        rows.extend({**row, "model": aggregate_model, "variant": "Tuned"} for row in aggregate)
        summed = component_result.pop("summed_forecasts")
        if summed is not None:
            forecasts[aggregate_model] = summed
        component_result["baseline_reconciliation"] = []
        for model in (
            key for key in BASELINES if key == "seasonal_naive" or key in config.included_methods
        ):
            summed_rows = _sum_customer_predictions(
                [row for row in component_result["predictions"] if row["model"] == model],
                len(components.weeks),
            )
            direct = {
                (row["origin"], row["target"], row["lead"]): row
                for row in rows if row["model"] == model
            }
            if len(summed_rows) != len(direct) or any(
                (row["origin"], row["target"], row["lead"]) not in direct
                or Decimal(row["actual"]) != Decimal(direct[(row["origin"], row["target"], row["lead"])]["actual"])
                for row in summed_rows
            ):
                raise ValueError(f"{aggregate_model} baseline {model} does not cover the same company actuals.")
            difference = max((
                abs(Decimal(row["prediction"]) - Decimal(direct[(row["origin"], row["target"], row["lead"])]["prediction"]))
                for row in summed_rows
            ), default=Decimal(0))
            if difference > Decimal("0.000001"):
                raise ValueError(f"{aggregate_model} baseline {model} does not reconcile to the company baseline.")
            component_result["baseline_reconciliation"].append({"model": model, "max_difference_gbp": str(difference)})
    if progress is not None:
        progress("Calculating final scores and next forecasts", len(plan.folds), len(plan.folds))
    # A failed comparison variant must never receive a favourable partial-period score.
    failed = {(entry["model"], entry["variant"]) for entry in errors}
    rows = [row for row in rows if (row["model"], row["variant"]) not in failed]
    for row in rows:
        start = date.fromisoformat(row["target"])
        row["shutdown"] = any(_event_features(start, events, frozenset({"shutdown"})))
        row["reviews"] = [
            f"Review: {period['label']}" for period in config.review_periods if in_review_period(period, start)
        ]
    scores = []
    methods = list(dict.fromkeys((row["model"], row["variant"]) for row in rows))
    groups = ["Overall"] + sorted({row["target"][:4] for row in rows}) + ["Recorded shutdown", "No shutdown recorded"]
    for model, variant in methods:
        method_rows = [row for row in rows if row["model"] == model and row["variant"] == variant]
        for group in groups:
            selected = [
                row for row in method_rows if group == "Overall"
                or row["target"][:4] == group
                or (group == "Recorded shutdown" and row["shutdown"])
                or (group == "No shutdown recorded" and not row["shutdown"])
            ]
            scores.append({"model": model, "variant": variant, "group": group, **_metrics(selected)})
        for lead in range(1, config.horizon + 1):
            scores.append({"model": model, "variant": variant, "group": f"Lead {lead}",
                           **_metrics([row for row in method_rows if row["lead"] == lead])})
        for period in config.review_periods:
            group = f"Review: {period['label']}"
            period_rows = [row for row in method_rows if group in row["reviews"]]
            scores.append({"model": model, "variant": variant, "group": group, **_metrics(period_rows)})
            for lead in range(1, config.horizon + 1):
                scores.append({
                    "model": model, "variant": variant, "group": f"{group} / Lead {lead}",
                    **_metrics([row for row in period_rows if row["lead"] == lead]),
                })
    review_periods = []
    for period in config.review_periods:
        targets = {
            row["target"] for row in rows if in_review_period(period, date.fromisoformat(row["target"]))
        }
        review_periods.append({**period, "group": f"Review: {period['label']}", "target_weeks": len(targets)})
        if not targets:
            plan.warnings.append(f"Review period {period['label']} has no evaluated target weeks.")
    starts = [plan.forecast_start + timedelta(weeks=i) for i in range(config.horizon)]
    fitted_orders = {}
    for model, params in latest.items():
        try:
            fitted = _fit(model, params, plan.forecast_data)
            forecasts[model] = _forecast_fitted(model, fitted, plan.forecast_data, starts)
            if base_model(model) == "auto_arima":
                # Auto ARIMA chooses its own order at every refit; record the one behind the next forecast.
                fitted_orders[model] = list(fitted.order)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"model": model, "variant": "Future forecast", "error": str(exc)})
    by_start = {week.start: week for week in weeks}
    earliest = _earliest(config, plan.forecast_start)
    last_year = [_last_year(by_start, start, earliest) for start in starts]
    forecasts["seasonal_naive"] = last_year
    factor = None
    if derived["growth_weeks"] is not None:
        factor = _growth_factors(by_start, plan.forecast_start, earliest)[derived["growth_weeks"]]
    if "seasonal_growth" in config.included_methods or "combined" in config.included_methods:
        forecasts["seasonal_growth"] = [None if value is None else value * factor for value in last_year]
    if "combined" in config.included_methods and derived["partner"] and derived["partner_settings"]:
        data = _data(weeks, plan.forecast_start, config, events, event_types)
        if data is None:
            errors.append({"model": "combined", "variant": "Future forecast",
                           "error": "The fixed combined partner has insufficient prior history."})
        else:
            try:
                partner_values = _recursive(derived["partner"], derived["partner_settings"], data, starts)
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                errors.append({"model": "combined", "variant": "Future forecast", "error": str(exc)})
            else:
                weight = derived["weight"]
                forecasts["combined"] = [
                    None if growth is None else weight * growth + (1 - weight) * float(learned)
                    for growth, learned in zip(forecasts["seasonal_growth"], partner_values)
                ]
    if config.planned_growth is not None:
        forecasts["planned_growth"] = [
            None if value is None else value * (1 + config.planned_growth / 100) for value in last_year
        ]
    if plan.split and split_choice:
        try:
            forecasts["split"] = _split_future(plan, config, events, event_types, split_choice, starts)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"model": "split", "variant": "Future forecast", "error": str(exc)})
    evaluated = {}
    for row in rows:
        if row["variant"] in ("Tuned", "Baseline"):
            evaluated.setdefault(row["model"], []).append(row)
    forecast_ranges = {
        model: future_ranges(evaluated[model], list(values)) for model, values in forecasts.items() if model in evaluated
    }
    comparable = [index for index, value in enumerate(last_year) if value is not None]
    base = sum(last_year[index] for index in comparable)
    forecast_growth = {
        model: 100 * (sum(float(values[index]) for index in comparable) / base - 1)
        for model, values in forecasts.items()
        if comparable and base > 0 and all(values[index] is not None for index in comparable)
    }
    return {
        "schema": "rolling-v1", "settings": config.as_dict(), "events": list(events),
        "event_types": sorted(event_types), "fit_upper_bound": plan.fit_count,
        "warnings": plan.warnings, "selections": selections, "scores": scores, "groups": groups,
        "review_periods": review_periods,
        "excluded": plan.excluded, "errors": errors, "predictions": rows,
        "forecast_settings": latest,
        **({"fitted_orders": fitted_orders} if fitted_orders else {}),
        "growth": {
            "recent_weeks": derived["growth_weeks"], "recent_factor": factor,
            "planned_percent": config.planned_growth, "combined_partner": derived["partner"],
            "combined_growth_weight": derived["weight"],
            "comparable_weeks": len(comparable), "last_year_total": str(base) if comparable else None,
            "forecast_vs_last_year": forecast_growth,
        },
        "forecast_ranges": forecast_ranges,
        "customer_forecasting": component_results.get("customer_sum"),
        "group_forecasting": component_results.get("customer_group_sum"),
        "split_forecasting": None if not plan.split else {
            "customers": list(config.split_customers), "share": plan.split["share"], "latest": split_choice,
        },
        "forecasts": [{
            "week_start": start.isoformat(),
            "predictions": {
                model: None if values[i] is None else str(values[i]) for model, values in forecasts.items()
            },
            "last_year": None if last_year[i] is None else str(last_year[i]),
            "shutdown": any(_event_features(start, events, frozenset({"shutdown"}))),
        } for i, start in enumerate(starts)],
    }
