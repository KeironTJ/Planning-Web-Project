"""Prior-only rolling forecasts with parameter selection before each evaluation year."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np

from app.forecasting.tuning_config import MODEL_NAMES, RollingSettings
from app.forecasting.customer_forecasting import CustomerSeries, build_customer_series
from app.forecasting.weekly_intake import IntakeWeek, financial_year, financial_year_start, score_forecasts
from scripts.weekly_model_tuning import (
    LOOKBACK, TrainingData, _event_features, _recursive, _training_data, _usable,
)


BASELINES = {
    "previous_week": "Previous week", "four_week_mean": "Four-week average",
    "seasonal_naive": "Same financial week last year",
}


@dataclass
class Origin:
    start: date
    data: TrainingData
    targets: list[IntakeWeek]
    seasonal: list[float]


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


def _monday_on_or_after(day: date) -> date:
    return day + timedelta(days=(-day.weekday()) % 7)


def _prior_financial_week(start: date) -> date:
    year = financial_year(start)
    number = (start - financial_year_start(year)).days // 7
    return financial_year_start(year - 1) + timedelta(weeks=number)


def _data(
    weeks: list[IntakeWeek], origin: date, config: RollingSettings,
    events: tuple[dict, ...], event_types: frozenset[str],
) -> TrainingData | None:
    earliest = config.training_start
    if config.window == "fixed":
        earliest = max(earliest, origin - timedelta(weeks=config.window_weeks))
    return _training_data([week for week in weeks if earliest <= week.start < origin], origin, events, event_types)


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
    if bool(event_types) != ("gradient_boosting_events" in config.models):
        raise ValueError("Select the business-event model and at least one event type together.")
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
            origins.append(Origin(start, data, targets, seasonal))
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
    # Conservative upper bound: assumes no reuse of identical candidate/default fits.
    fits = sum(
        len(config.candidates(model)) * len(fold.tuning) + 2 * len(fold.evaluation)
        for fold in folds for model in config.models
    ) + len(config.models)
    if config.segmentation_model:
        fits += 6 * sum(
            len(config.candidates(config.segmentation_model)) * len(fold.tuning) + len(fold.evaluation)
            for fold in folds
        ) + 6
    if fits > config.fit_budget:
        raise ValueError(
            f"This configuration needs up to {fits:,} fits, above your {config.fit_budget:,} fit budget. "
            "Reduce candidate lists, increase the retraining interval, shorten evaluation or raise the budget."
        )
    forecast_start = weeks[-1].start + timedelta(weeks=1)
    forecast_data = _data(weeks, forecast_start, config, events, event_types)
    if forecast_data is None:
        raise ValueError("The next forecast needs four consecutive usable recent weeks and sufficient training.")
    customers = None
    if config.segmentation_model:
        if customer_rows is None:
            raise ValueError("Customer forecasting requires captured customer-ID observations.")
        customers = build_customer_series(customer_rows, weeks, captured_on, config, period)
    warnings = [
        "Retrospective single-snapshot development evidence, not an untouched holdout or historical as-of test.",
        "Recorded event inputs are hindsight-informed; no event recorded does not establish that none occurred.",
        "Targets use the same eligibility for all methods, including the seasonal baseline. Missing values are never filled.",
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
            "Top-five identities are frozen using only usable history before the first tuning origin; "
            "they may differ from today's largest customers. New and unattributed customers remain in the remainder.",
            "Customer targets are recorded contributions: absent attributed value is zero only in an observed company week. "
            "Missing company weeks stay missing; historical source coverage is still unverified.",
            "Per-stream parameters are selected on earlier MAE, which remains defined for all-zero customer targets. "
            "Aggregate accuracy is scored from summed forecasts, never averaged customer WAPEs.",
            "Summed previous-week, four-week-mean and seasonal-naive customer baselines reproduce their company-wide "
            "counterparts; segmentation benefits must come from the separate learned forecasts.",
        ])
    return EvaluationPlan(folds, excluded, fits, forecast_data, forecast_start, warnings, customers)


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
        if model in BASELINES:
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
            value = seasonal if model == "seasonal_naive" else values[(week.start - origin.start).days // 7]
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


def _compare_customers(plan: EvaluationPlan, config: RollingSettings) -> dict:
    customers = plan.customers
    if customers is None:
        raise ValueError("Customer series were not prepared.")
    all_origins = [origin for fold in plan.folds for origin in fold.tuning + fold.evaluation]
    selections, component_rows, future, errors = [], [], {}, []
    starts = [plan.forecast_start + timedelta(weeks=i) for i in range(config.horizon)]
    for stream, weeks in customers.weeks.items():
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
                raise ValueError(f"{fold.year} {stream}: no customer model candidate completed: {candidates}")
            winner = min(eligible, key=lambda entry: Decimal(entry["mae"]))
            latest = winner["settings"]
            selections.append({
                "year": fold.year, "stream": stream, "selected": latest, "metric": "mae",
                "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
                "candidates": candidates,
            })
            for model in BASELINES:
                predictions = _predictions(model, {}, evaluation, config.horizon)
                component_rows.extend({**row, "stream": stream, "model": model} for row in predictions)
            try:
                predictions = _predictions(config.segmentation_model, latest, evaluation, config.horizon)
                component_rows.extend({**row, "stream": stream, "model": config.segmentation_model} for row in predictions)
            except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                errors.append({
                    "year": fold.year, "model": "customer_sum", "variant": "Tuned",
                    "error": f"{stream}: {exc}",
                })
        data = _data(weeks, plan.forecast_start, config, (), frozenset())
        if data is None or latest is None:
            raise ValueError(f"{stream}: next customer forecast history/settings are unavailable.")
        try:
            future[stream] = [str(value) for value in _recursive(config.segmentation_model, latest, data, starts)]
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"model": "customer_sum", "variant": "Future forecast", "error": f"{stream}: {exc}"})
    learned = [row for row in component_rows if row["model"] == config.segmentation_model]
    comparison_failed = any(entry["variant"] == "Tuned" for entry in errors)
    aggregate = [] if comparison_failed else _sum_customer_predictions(learned, len(customers.weeks))
    if comparison_failed:
        component_rows = [row for row in component_rows if row["model"] != config.segmentation_model]
    scores = []
    for stream in customers.weeks:
        for model in (*BASELINES, config.segmentation_model):
            sample = [row for row in component_rows if row["stream"] == stream and row["model"] == model]
            if model == config.segmentation_model and comparison_failed:
                continue
            for group in ["Overall"] + sorted({row["target"][:4] for row in sample}):
                scores.append({
                    "stream": stream, "model": model, "group": group,
                    **_metrics([row for row in sample if group == "Overall" or row["target"][:4] == group]),
                })
    summed_forecasts = None
    if len(future) == len(customers.weeks):
        summed_forecasts = [
            sum((Decimal(values[index]) for values in future.values()), Decimal(0))
            for index in range(config.horizon)
        ]
    return {
        "ranking": customers.ranking, "model": config.segmentation_model,
        "streams": list(customers.weeks), "selections": selections, "scores": scores,
        "predictions": component_rows, "aggregate": aggregate, "future": future,
        "summed_forecasts": summed_forecasts, "errors": errors,
    }


def run_evaluation(
    weeks: list[IntakeWeek], captured_on: date, config: RollingSettings,
    events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
    *, customer_rows: list[dict] | None = None, period: tuple[date, date] | None = None,
) -> dict:
    plan = prepare_evaluation(
        weeks, captured_on, config, events, event_types, customer_rows=customer_rows, period=period,
    )
    selections, rows, forecasts, errors = [], [], {}, []
    latest = {}
    for fold in plan.folds:
        for model in config.models:
            candidates = []
            for params in config.candidates(model):
                try:
                    predictions = _predictions(model, params, fold.tuning, config.horizon)
                    score = _metrics(predictions)
                    if score[config.metric] is None:
                        raise ValueError(f"{config.metric.upper()} is undefined for the tuning actuals.")
                    candidates.append({"settings": params, **score})
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                    candidates.append({"settings": params, "error": str(exc)})
            eligible = [candidate for candidate in candidates if "error" not in candidate]
            if not eligible:
                raise ValueError(f"{fold.year}: no {MODEL_NAMES[model]} candidate completed: {candidates}")
            winner = min(eligible, key=lambda candidate: Decimal(candidate[config.metric]))
            latest[model] = winner["settings"]
            selections.append({
                "year": fold.year, "model": model, "selected": winner["settings"],
                "tuning_first": fold.tuning[0].start.isoformat(),
                "tuning_last": (fold.tuning[-1].start + timedelta(weeks=config.horizon - 1)).isoformat(),
                "candidates": candidates,
            })
            variants = (("Default", config.candidates(model)[0]), ("Tuned", winner["settings"]))
            prediction_cache = {}
            for variant, params in variants:
                try:
                    key = str(params)
                    if key not in prediction_cache:
                        prediction_cache[key] = _predictions(model, params, fold.evaluation, config.horizon)
                    rows.extend({**row, "model": model, "variant": variant} for row in prediction_cache[key])
                except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
                    errors.append({"year": fold.year, "model": model, "variant": variant, "error": str(exc)})
        for model in BASELINES:
            rows.extend(
                {**row, "model": model, "variant": "Baseline"}
                for row in _predictions(model, {}, fold.evaluation, config.horizon)
            )
    customer_result = None
    if plan.customers is not None:
        customer_result = _compare_customers(plan, config)
        errors.extend(customer_result.pop("errors"))
        aggregate = customer_result.pop("aggregate")
        reference = {
            (row["origin"], row["target"], row["lead"]): Decimal(row["actual"])
            for row in rows if row["model"] == "previous_week"
        }
        for row in aggregate:
            key = (row["origin"], row["target"], row["lead"])
            if key not in reference or Decimal(row["actual"]) != reference[key]:
                raise ValueError("Summed customer actuals do not match company comparison targets.")
        if aggregate and len(aggregate) != len(reference):
            raise ValueError("Customer forecasts do not cover every company comparison target.")
        rows.extend({**row, "model": "customer_sum", "variant": "Tuned"} for row in aggregate)
        summed = customer_result.pop("summed_forecasts")
        if summed is not None:
            forecasts["customer_sum"] = summed
        customer_result["baseline_reconciliation"] = []
        for model in BASELINES:
            summed_rows = _sum_customer_predictions(
                [row for row in customer_result["predictions"] if row["model"] == model],
                len(plan.customers.weeks),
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
                raise ValueError(f"Customer baseline {model} does not cover the same company actuals.")
            difference = max((
                abs(Decimal(row["prediction"]) - Decimal(direct[(row["origin"], row["target"], row["lead"])]["prediction"]))
                for row in summed_rows
            ), default=Decimal(0))
            if difference > Decimal("0.000001"):
                raise ValueError(f"Customer baseline {model} does not reconcile to the company baseline.")
            customer_result["baseline_reconciliation"].append({"model": model, "max_difference_gbp": str(difference)})
    # A failed comparison variant must never receive a favourable partial-period score.
    failed = {(entry["model"], entry["variant"]) for entry in errors}
    rows = [row for row in rows if (row["model"], row["variant"]) not in failed]
    for row in rows:
        start = date.fromisoformat(row["target"])
        row["shutdown"] = any(_event_features(start, events, frozenset({"shutdown"})))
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
    starts = [plan.forecast_start + timedelta(weeks=i) for i in range(config.horizon)]
    for model, params in latest.items():
        try:
            forecasts[model] = _recursive(model, params, plan.forecast_data, starts)
        except (ValueError, RuntimeError, np.linalg.LinAlgError) as exc:
            errors.append({"model": model, "variant": "Future forecast", "error": str(exc)})
    return {
        "schema": "rolling-v1", "settings": config.as_dict(), "events": list(events),
        "event_types": sorted(event_types), "fit_upper_bound": plan.fit_count,
        "warnings": plan.warnings, "selections": selections, "scores": scores, "groups": groups,
        "excluded": plan.excluded, "errors": errors, "predictions": rows,
        "forecast_settings": latest,
        "customer_forecasting": customer_result,
        "forecasts": [{
            "week_start": start.isoformat(),
            "predictions": {model: str(values[i]) for model, values in forecasts.items()},
            "shutdown": any(_event_features(start, events, frozenset({"shutdown"}))),
        } for i, start in enumerate(starts)],
    }
