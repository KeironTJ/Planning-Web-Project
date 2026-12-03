"""Persist and run development comparisons without relying on worker memory."""

import hashlib
import importlib.util
import json
import logging
import platform
import threading
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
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
            prepare_evaluation(_completed_weeks(extract), extract.captured_at.date(), config,
                               tuple(events), event_types,
                               customer_rows=_customer_observations(extract, config.segmentation_model),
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


def _customer_observations(extract: ForecastDataExtract, segmentation_model: str) -> list[dict] | None:
    if not segmentation_model:
        return None
    if "customer_id" not in extract.source_settings.get("fields", ()):
        raise ValueError("This extract has no captured customer IDs. Leave customer forecasting off or choose another extract.")
    return [data for (data,) in ForecastDataRecord.query.filter_by(extract_id=extract.id).with_entities(
        ForecastDataRecord.data,
    ).yield_per(500)]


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
                        result=result)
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
    from . import customer_forecasting, tuning_config, weekly_intake

    sources = {
        "rolling_model_tuning.py": rolling_model_tuning.__file__,
        "tuning_config.py": tuning_config.__file__,
        "weekly_model_tuning.py": weekly_model_tuning.__file__,
        "weekly_model_comparison.py": weekly_model_comparison.__file__,
        "weekly_intake.py": weekly_intake.__file__,
        "experiments.py": __file__,
        "customer_forecasting.py": customer_forecasting.__file__,
    }

    def hashes():
        return {name: hashlib.sha256(Path(path).read_bytes()).hexdigest() for name, path in sources.items()}

    before = hashes()
    weeks = _completed_weeks(extract)
    config = tuning_config.RollingSettings.parse(settings)
    result = rolling_model_tuning.run_evaluation(
        weeks, extract.captured_at.date(), config, events, event_types,
        customer_rows=_customer_observations(extract, config.segmentation_model), period=extract.order_period,
    )
    if hashes() != before:
        raise ValueError("Experiment source files changed during the run; rerun it.")
    return {
        "kind": "tuning", "analysis_rules": RULES, "python": platform.python_version(),
        "scikit_learn": weekly_model_comparison.sklearn_version,
        "statsmodels": weekly_model_comparison.statsmodels_version,
        "code_sha256": before, "completed_weeks": len(weeks), **result,
    }
