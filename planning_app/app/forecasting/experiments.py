"""Persist and run development comparisons without relying on worker memory."""

import hashlib
import importlib.util
import json
import logging
import platform
import threading
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.extensions import db

from .data_quality import _lock_extract
from .business_events import snapshot_events
from .models import ForecastDataExtract, ForecastDataRecord, ForecastExperiment
from .weekly_intake import REQUIRED_FIELDS, RULES, explore_intake_history


logger = logging.getLogger(__name__)
TIMEOUT = timedelta(hours=6)


def dependencies_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("sklearn", "statsmodels"))


def start_experiment(
    extract_id: int, identity: str, user_id: int | None, *, kind: str = "comparison",
    shutdown_periods: tuple[tuple[date, date], ...] = (),
    event_types: frozenset[str] = frozenset(),
    rolling_settings: dict | None = None,
) -> ForecastExperiment:
    if kind not in ("comparison", "tuning"):
        raise ValidationError("Choose a valid experiment type.")
    if any(start > end for start, end in shutdown_periods):
        raise ValidationError("A shutdown start date must not be after its end date.")
    if not event_types.issubset({"shutdown", "promotion"}) or (kind != "tuning" and event_types):
        raise ValidationError("Choose valid business event features for tuning.")
    extract = _lock_extract(extract_id, identity)
    if not REQUIRED_FIELDS.issubset(extract.source_settings.get("fields", ())):
        db.session.rollback()
        raise ValidationError("This extract does not contain the fields needed for weekly GBP.")
    events = snapshot_events() if kind == "tuning" else []
    if rolling_settings is not None:
        if kind != "tuning":
            raise ValidationError("Rolling settings are only supported for tuning.")
        from .tuning_config import RollingSettings
        from scripts.rolling_model_tuning import prepare_evaluation

        try:
            config = RollingSettings.parse(rolling_settings)
            weeks, _ = _target_weeks(extract, config, tuple(events))
            prepare_evaluation(weeks, extract.captured_at.date(), config,
                               tuple(events), event_types,
                               customer_rows=_aggregation_observations(extract, config),
                               period=extract.order_period)
        except ValueError as exc:
            db.session.rollback()
            raise ValidationError(str(exc)) from exc
        rolling_settings = config.as_dict()
    now = datetime.now(timezone.utc)
    db.session.execute(
        update(ForecastExperiment)
        .where(
            ForecastExperiment.active_key == "active",
            ForecastExperiment.requested_at < now - TIMEOUT,
        )
        .values(status="failed", active_key=None, finished_at=now,
                error="The run exceeded six hours or was interrupted. Start a new run.")
        .execution_options(synchronize_session=False)
    )
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, requested_by_id=user_id,
        requested_at=now, status="queued", active_key="active",
        kind=kind,
        display_summary=(
            {"settings": rolling_settings or {}, "decision": None, "decision_history": [], "scorecard": None}
            if kind == "tuning" else None
        ),
        result={
            "kind": "tuning",
            "shutdown_periods": [[start.isoformat(), end.isoformat()] for start, end in shutdown_periods],
            "event_types": sorted(event_types),
            "events": events,
            **({"schema": "rolling-v1", "settings": rolling_settings} if rolling_settings is not None else {}),
        } if kind == "tuning" else None,
    )
    db.session.add(run)
    try:
        db.session.flush()
        db.session.add(AuditLog(
            user_id=user_id, action="forecast_experiment_started",
            resource="forecast_data_extract",
            details=json.dumps({"extract_id": extract.id, "experiment_id": run.id, "kind": kind}),
        ))
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if (
            constraint == "forecast_experiments_active_key_key"
            or str(exc.orig) == "UNIQUE constraint failed: forecast_experiments.active_key"
        ):
            raise ValidationError("Another model experiment is already running. Wait for it to finish.") from exc
        raise
    return run


def _extract_rows(extract: ForecastDataExtract) -> list[dict]:
    return [data for (data,) in ForecastDataRecord.query.filter_by(extract_id=extract.id).with_entities(
        ForecastDataRecord.data,
    ).yield_per(500)]


def zero_shutdown_weeks(weeks: list, events: tuple[dict, ...]) -> tuple[list, list[str]]:
    """Record weeks with no releases inside a recorded company-wide shutdown as zero intake.

    Order processing is closed then, so demand is deferred to the following weeks rather than
    unobserved. Weeks with any release, exception or partial coverage are left unchanged.
    """
    shutdowns = [
        (date.fromisoformat(event["start"]), date.fromisoformat(event["end"]))
        for event in events if event["event_type"] == "shutdown" and event["scope"] == "all"
    ]
    result, filled = [], []
    for week in weeks:
        if (
            week.net_gbp is None and not week.releases and not week.exceptions and not week.partial
            and any(start <= week.end and end >= week.start for start, end in shutdowns)
        ):
            week = replace(week, net_gbp=Decimal(0))
            filled.append(week.start.isoformat())
        result.append(week)
    return result, filled


def _target_weeks(extract: ForecastDataExtract, config, events: tuple[dict, ...] = ()) -> tuple[list, dict]:
    """Company weeks, or the selected customers'/groups' reconciled contributions."""
    from .customer_forecasting import SCOPE_SOURCES, build_scoped_weeks

    weeks = _completed_weeks(extract)
    filled: list[str] = []
    if config.shutdown_zero:
        weeks, filled = zero_shutdown_weeks(weeks, events)
    extra = {"shutdown_zero_weeks": filled} if config.shutdown_zero else {}
    if config.scope == "company":
        return weeks, {"scope": "company", "keys": [], **extra}
    field = SCOPE_SOURCES[config.scope][1]
    if field not in extract.source_settings.get("fields", ()):
        raise ValueError(f"This extract has no captured {field.replace('_', ' ')} values. Forecast the whole company instead.")
    weeks, target = build_scoped_weeks(
        _extract_rows(extract), weeks, extract.captured_at.date(), config.scope, config.scope_keys,
        extract.order_period,
    )
    return weeks, {**target, **extra}


def target_options(extract: ForecastDataExtract | None) -> dict[str, dict[str, str]]:
    """Selectable customers/groups as {scope: {key: label}} for fields captured in the extract."""
    from .customer_forecasting import SCOPE_SOURCES, scope_choices
    from .customer_review import customer_choices

    if extract is None:
        return {}
    fields = extract.source_settings.get("fields", ())
    available = {scope: field for scope, (_, field) in SCOPE_SOURCES.items() if field in fields}
    if not available:
        return {}
    rows = _extract_rows(extract)
    options = {}
    for scope, field in available.items():
        keys = scope_choices(rows, field)
        labels = customer_choices(rows) if scope == "customers" else {}
        options[scope] = {key: labels.get(key, key) for key in keys}
    return options


DECISIONS = {"keep": "Keep", "reject": "Reject", "investigate": "Investigate further"}


def record_decision(run: ForecastExperiment, values, user) -> None:
    result = run.result or {}
    if run.status != "completed" or result.get("schema") != "rolling-v1":
        raise ValidationError("Record decisions only for completed rolling experiments.")
    decision = values.get("decision", "")
    finding = values.get("finding", "").strip()
    next_action = values.get("next_action", "").strip()
    if decision not in DECISIONS:
        raise ValidationError("Choose keep, reject or investigate further.")
    if not finding or len(finding) > 2000 or len(next_action) > 1000:
        raise ValidationError("Enter a finding (up to 2,000 characters) and an optional next action (up to 1,000).")
    entry = {
        "decision": decision, "finding": finding, "next_action": next_action,
        "recorded_by": getattr(user, "email", None), "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    # Reassign the JSON so the change is persisted; earlier decisions are kept as history.
    run.result = {**result, "decision": entry, "decision_history": [*result.get("decision_history", []), entry]}
    display_summary = run.display_summary or _display_summary(run.result)
    run.display_summary = {
        **display_summary,
        "decision": entry,
        "decision_history": run.result["decision_history"],
    }
    db.session.add(AuditLog(
        user_id=getattr(user, "id", None), action="forecast_experiment_decision",
        resource="forecast_experiment", details=json.dumps({"experiment_id": run.id, "decision": decision}),
    ))
    db.session.commit()


def summarise_run(result: dict | None) -> dict | None:
    """Compare saved methods with both lag-one and seasonal references, without forcing an ML winner."""
    if not result or result.get("schema") != "rolling-v1" or "scores" not in result:
        return None

    def number(value):
        return float(value) if value is not None else None

    overall = {(row["model"], row["variant"]): row for row in result["scores"] if row["group"] == "Overall"}
    lead_scores, review_scores = {}, {}
    for row in result["scores"]:
        if row["group"].startswith("Lead "):
            lead_scores.setdefault((row["model"], row["variant"]), {})[row["group"]] = number(row["wape"])
        elif row["group"].startswith("Review: "):
            review_scores.setdefault((row["model"], row["variant"]), {})[row["group"]] = {
                "wape": number(row["wape"]), "pairs": row["pairs"],
            }
    baseline = overall.get(("seasonal_naive", "Baseline"))
    baseline_wape = number(baseline["wape"]) if baseline else None
    baseline_leads = lead_scores.get(("seasonal_naive", "Baseline"), {})
    previous = overall.get(("previous_week", "Baseline"))
    previous_wape = number(previous["wape"]) if previous else None
    methods = []
    for key, row in overall.items():
        wape = number(row["wape"])
        leads = lead_scores.get(key, {})
        compared = [lead for lead, value in leads.items()
                    if value is not None and baseline_leads.get(lead) is not None]
        methods.append({
            "model": key[0], "variant": key[1], "pairs": row["pairs"], "wape": wape,
            "weeks": row["weeks"], "mae": number(row["mae"]),
            "bias": number(row["bias"]),
            "vs_baseline": wape - baseline_wape if wape is not None and baseline_wape is not None else None,
            "vs_previous_week": wape - previous_wape if wape is not None and previous_wape is not None else None,
            "leads_better": sum(leads[lead] < baseline_leads[lead] for lead in compared),
            "leads_compared": len(compared),
            "reviews": review_scores.get(key, {}),
        })
    methods.sort(key=lambda item: (item["wape"] is None, item["wape"] or 0))
    display_methods = [item for item in methods if item["variant"] != "Default"]
    _add_scorecard(result, methods, baseline_wape)
    winner = next((item for item in display_methods if item["wape"] is not None), None)
    best = next((item for item in display_methods if item["variant"] == "Tuned" and item["wape"] is not None), None)
    return {"methods": methods, "baseline_wape": baseline_wape, "best": best,
            "display_methods": display_methods, "winner": winner, "previous_wape": previous_wape,
            "baseline_reviews": review_scores.get(("seasonal_naive", "Baseline"), {})}


def _display_summary(result: dict | None) -> dict:
    """Keep the tuning log's display data separate from large prediction payloads."""
    result = result or {}
    return {
        "settings": result.get("settings") or {},
        "decision": result.get("decision"),
        "decision_history": result.get("decision_history") or [],
        "scorecard": summarise_run(result),
    }


def backfill_display_summaries(*, dry_run: bool = False) -> int:
    """Cache completed experiment summaries that predate the summary column."""
    ids = ForecastExperiment.query.filter_by(status="completed").filter(
        ForecastExperiment.display_summary.is_(None),
    ).order_by(ForecastExperiment.id).with_entities(ForecastExperiment.id).all()
    if dry_run:
        return len(ids)
    updated = 0
    for (run_id,) in ids:
        run = db.session.get(ForecastExperiment, run_id)
        if run is None or run.display_summary is not None:
            continue
        result = run.result or {}
        kind = result.get("kind")
        if kind not in ("comparison", "tuning"):
            kind = "tuning" if result.get("schema") == "rolling-v1" else "comparison"
        run.kind = kind
        run.display_summary = _display_summary(result)
        db.session.commit()
        updated += 1
    return updated


def _add_scorecard(result: dict, methods: list[dict], baseline_wape: float | None) -> None:
    """Planning-level measures: 4-week totals, skill and bias relative to typical weekly intake, and ranges."""
    from .evaluation_diagnostics import block_metrics, by_method, range_coverage

    rows = by_method(result.get("predictions", []))
    horizon = int(result.get("settings", {}).get("horizon", 0) or 0)
    blocks = {key: block_metrics(items, horizon) for key, items in rows.items()}
    baseline_block = blocks.get(("seasonal_naive", "Baseline"), {}).get("wape")
    for item in methods:
        wape, mae, bias = item["wape"], item["mae"], item["bias"]
        mean_actual = mae / (wape / 100) if wape and mae else None
        item["bias_pct"] = 100 * bias / mean_actual if bias is not None and mean_actual else None
        item["skill"] = 100 * (1 - wape / baseline_wape) if wape is not None and baseline_wape else None
        block = blocks.get((item["model"], item["variant"]), {})
        item["block_wape"] = block.get("wape")
        item["block_skill"] = (
            100 * (1 - item["block_wape"] / baseline_block)
            if item["block_wape"] is not None and baseline_block else None
        )
        coverage = range_coverage(rows[(item["model"], item["variant"])]) if (item["model"], item["variant"]) in rows else {}
        item["range_hit"] = coverage.get("hit_rate")
        item["range_scored"] = coverage.get("scored", 0)
        item["range_width"] = coverage.get("mean_width")


def diagnose_run(result: dict | None) -> dict | None:
    """Prior-only ranges for charting and error-pattern screening for each displayed method."""
    from .evaluation_diagnostics import by_method, error_patterns, prior_ranges

    if not result or result.get("schema") != "rolling-v1" or not result.get("predictions"):
        return None
    rows = by_method(result["predictions"])
    return {
        "predictions": [row for items in rows.values() for row in prior_ranges(items)],
        "patterns": {
            f"{model}|{variant}": error_patterns(items)
            for (model, variant), items in rows.items() if variant != "Default"
        },
    }


def _completed_weeks(extract: ForecastDataExtract):
    query = ForecastDataRecord.query.filter_by(extract_id=extract.id)
    if query.count() != extract.row_count:
        raise ValueError("Saved row count does not match the capture metadata.")
    records = query.with_entities(
        ForecastDataRecord.data,
    ).yield_per(500)
    profile = explore_intake_history(
        (data for (data,) in records), extract.captured_at.date(), period=extract.order_period,
    )
    weeks = [week for week in profile.weeks if not week.partial]
    if not weeks:
        raise ValueError("This extract has no completed financial weeks.")
    return weeks


def _aggregation_observations(extract: ForecastDataExtract, config) -> list[dict] | None:
    from .customer_forecasting import SCOPE_SOURCES

    if not config.segmentation_model and not config.split_customers:
        return None
    levels = set(config.aggregation_levels if config.segmentation_model else ())
    if config.split_customers:
        levels.add("customers")
    for scope in sorted(levels):
        field = SCOPE_SOURCES[scope][1]
        if field not in extract.source_settings.get("fields", ()):
            label = "customer IDs" if scope == "customers" else "Epicor customer groups"
            raise ValueError(f"This extract has no captured {label}. Leave this total model off or choose another extract.")
    return _extract_rows(extract)


def _result_for_extract(extract: ForecastDataExtract) -> dict:
    from scripts import weekly_intake_review, weekly_model_comparison
    from . import weekly_intake

    sources = {
        "weekly_model_comparison.py": weekly_model_comparison.__file__,
        "weekly_intake_review.py": weekly_intake_review.__file__,
        "weekly_intake.py": weekly_intake.__file__,
        "experiments.py": __file__,
    }

    def source_hashes() -> dict:
        return {
            name: hashlib.sha256(Path(path).read_bytes()).hexdigest()
            for name, path in sources.items()
        }

    hashes = source_hashes()
    weeks = _completed_weeks(extract)
    outliers, scenarios = weekly_model_comparison.calculate_comparisons(weeks)
    if not scenarios[0][1].forecasts:
        raise ValueError("Not enough usable history for a model comparison.")
    results = []
    for label, comparison in scenarios:
        forecasts = []
        for item in comparison.forecasts:
            row = asdict(item)
            row["week_start"] = item.week_start.isoformat()
            for key in (
                "actual", "previous_week", "four_week_mean", "regression", "arima",
                "gradient_boosting", "gradient_boosting_week",
            ):
                row[key] = str(row[key])
            forecasts.append(row)
        results.append({
            "label": label, "insufficient_training": comparison.insufficient_training,
            "forecasts": forecasts,
        })
    if source_hashes() != hashes:
        raise ValueError("Experiment source files changed during the run; rerun it.")
    return {
        "analysis_rules": RULES,
        "python": platform.python_version(),
        "scikit_learn": weekly_model_comparison.sklearn_version,
        "statsmodels": weekly_model_comparison.statsmodels_version,
        "code_sha256": hashes,
        "settings": {
            "minimum_training_rows": weekly_model_comparison.MIN_TRAINING_ROWS,
            "lookback": weekly_model_comparison.LOOKBACK,
            "linear": "One-lag linear regression",
            "arima": "ARIMA(1,1,0), no drift, prior-only scaling, Powell maxiter 500",
            "boosting": "Four lags, 30 trees, depth 2, learning rate 0.05, min leaf 3, seed 42",
            "boosting_week": "Same boosting settings and four lags plus target financial week number (1-53)",
        },
        "completed_weeks": len(weeks),
        "unavailable_weeks": [week.start.isoformat() for week in weeks if week.net_gbp is None],
        "quality_flagged_weeks": [week.start.isoformat() for week in weeks if week.exceptions],
        "outliers": [day.isoformat() for day in sorted(outliers)],
        "scenarios": results,
    }


def _tuning_result_for_extract(
    extract: ForecastDataExtract, shutdown_periods: tuple[tuple[date, date], ...],
    *, events: tuple[dict, ...] = (), event_types: frozenset[str] = frozenset(),
) -> dict:
    from scripts import weekly_model_comparison, weekly_model_tuning
    from . import weekly_intake

    sources = {
        "weekly_model_tuning.py": weekly_model_tuning.__file__,
        "weekly_model_comparison.py": weekly_model_comparison.__file__,
        "weekly_intake.py": weekly_intake.__file__,
        "experiments.py": __file__,
    }

    def source_hashes() -> dict:
        return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for name, path in sources.items()}

    hashes = source_hashes()
    weeks = _completed_weeks(extract)
    result = weekly_model_tuning.tune_and_forecast(
        weeks, extract.captured_at.date(), shutdown_periods, events=events, event_types=event_types,
    )
    if source_hashes() != hashes:
        raise ValueError("Experiment source files changed during the run; rerun it.")
    return {
        "kind": "tuning", "analysis_rules": RULES, "python": platform.python_version(),
        "scikit_learn": weekly_model_comparison.sklearn_version,
        "statsmodels": weekly_model_comparison.statsmodels_version,
        "code_sha256": hashes, "completed_weeks": len(weeks), **result,
    }


def _execute_experiment(app, run_id: int) -> None:
    with app.app_context():
        kind = "comparison"
        try:
            claimed = db.session.execute(
                update(ForecastExperiment)
                .where(ForecastExperiment.id == run_id, ForecastExperiment.status == "queued")
                .values(status="running")
            ).rowcount
            db.session.commit()
            if claimed != 1:
                return
            run = db.session.get(ForecastExperiment, run_id)
            kind = (run.result or {}).get("kind", "comparison")
            extract = db.session.get(ForecastDataExtract, run.extract_id)
            if extract is None or extract.content_hash != run.extract_hash:
                raise ValueError("The saved extract is unavailable or its identity changed.")
            if (run.result or {}).get("schema") == "rolling-v1":
                result = _rolling_result_for_extract(
                    extract, run.result["settings"], tuple(run.result["events"]),
                    frozenset(run.result["event_types"]),
                )
            else:
                result = (
                    _tuning_result_for_extract(extract, tuple(
                        (date.fromisoformat(start), date.fromisoformat(end))
                        for start, end in (run.result or {}).get("shutdown_periods", [])
                    ), events=tuple((run.result or {}).get("events", [])),
                        event_types=frozenset((run.result or {}).get("event_types", []))) if kind == "tuning"
                    else _result_for_extract(extract)
                )
            db.session.execute(
                update(ForecastExperiment)
                .where(ForecastExperiment.id == run_id, ForecastExperiment.status == "running")
                .values(status="completed", active_key=None, finished_at=datetime.now(timezone.utc),
                        kind=result.get("kind", kind), result=result,
                        display_summary=_display_summary(result) if kind == "tuning" else None)
            )
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Forecast experiment %d failed", run_id)
            reason = (
                "Forecasting packages are not installed. See the experiment setup instructions."
                if isinstance(exc, ImportError) else
                str(exc) if kind == "tuning" and isinstance(exc, (ValueError, RuntimeError)) else
                "The experiment failed. Check the application logs before retrying."
            )
            db.session.execute(
                update(ForecastExperiment)
                .where(ForecastExperiment.id == run_id, ForecastExperiment.status.in_(("queued", "running")))
                .values(status="failed", active_key=None, finished_at=datetime.now(timezone.utc), error=reason)
            )
            db.session.commit()


def launch_experiment(app, run_id: int) -> None:
    threading.Thread(
        target=_execute_experiment, args=(app, run_id),
        name=f"forecast-experiment-{run_id}", daemon=True,
    ).start()


def _rolling_result_for_extract(
    extract: ForecastDataExtract, settings: dict, events: tuple[dict, ...], event_types: frozenset[str],
) -> dict:
    from scripts import rolling_model_tuning, weekly_model_comparison, weekly_model_tuning
    from . import customer_forecasting, evaluation_diagnostics, tuning_config, weekly_intake

    sources = {
        "rolling_model_tuning.py": rolling_model_tuning.__file__,
        "tuning_config.py": tuning_config.__file__,
        "weekly_model_tuning.py": weekly_model_tuning.__file__,
        "weekly_model_comparison.py": weekly_model_comparison.__file__,
        "weekly_intake.py": weekly_intake.__file__,
        "experiments.py": __file__,
        "customer_forecasting.py": customer_forecasting.__file__,
        "evaluation_diagnostics.py": evaluation_diagnostics.__file__,
    }

    def hashes():
        return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for name, path in sources.items()}

    before = hashes()
    config = tuning_config.RollingSettings.parse(settings)
    weeks, target = _target_weeks(extract, config, events)
    result = rolling_model_tuning.run_evaluation(
        weeks, extract.captured_at.date(), config, events, event_types,
        customer_rows=_aggregation_observations(extract, config), period=extract.order_period,
    )
    if config.shutdown_zero:
        filled = target.get("shutdown_zero_weeks", [])
        result["warnings"].append(
            f"Recorded-shutdown weeks with no releases are treated as zero intake ({len(filled)} weeks"
            + (f": {', '.join(filled)}" if filled else "") + "). This assumes order entry was closed, "
            "so demand moved to later weeks; these zero weeks are also scored as targets."
        )
    if config.scope != "company":
        result["warnings"].extend([
            "Scoped target: recorded net GBP of releases whose captured label matches the selection. "
            "Labels are as captured in this extract, not verified historical memberships; releases with "
            "missing or conflicting labels are excluded from the selection.",
            "Scoped accuracy describes this selection only; it does not show that the company forecast improves. "
            "Company-wide recorded events remain features unless their scope is reviewed separately.",
        ])
    if hashes() != before:
        raise ValueError("Experiment source files changed during the run; rerun it.")
    return {
        "kind": "tuning", "analysis_rules": RULES, "python": platform.python_version(),
        "scikit_learn": weekly_model_comparison.sklearn_version,
        "statsmodels": weekly_model_comparison.statsmodels_version,
        "code_sha256": before, "completed_weeks": len(weeks), "target": target, **result,
    }
