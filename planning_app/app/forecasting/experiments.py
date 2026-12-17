"""Persist model research and run it separately from operational forecasting."""

import hashlib
import importlib.metadata
import importlib.util
import json
import logging
import platform
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from app.auth.models import AuditLog
from app.core.exceptions import NotFoundError, ValidationError
from app.extensions import db

from .data_quality import _lock_extract
from .business_events import snapshot_events
from .models import ForecastDataExtract, ForecastDataRecord, ForecastExperiment
from .weekly_intake import REQUIRED_FIELDS, RULES, explore_intake_history


logger = logging.getLogger(__name__)
TIMEOUT = timedelta(hours=6)
QUIET_AFTER = timedelta(minutes=5)
ACTIVE_STATUSES = ("queued", "running", "cancelling")
# Research runs waiting behind the active run; each still runs one at a time.
MAX_QUEUED = 10


def dependencies_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("sklearn", "statsmodels"))


def research_allowed(extract: ForecastDataExtract) -> bool:
    return (
        current_app.config["APP_ENVIRONMENT"] != "production"
        or (extract.source_settings or {}).get("capture_environment") == "production"
    )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _activated_at(run: ForecastExperiment) -> datetime:
    """When the run took the active slot: on request, or later when promoted from the queue."""
    value = (run.display_summary or {}).get("activated_at")
    return _aware(datetime.fromisoformat(value) if value else run.requested_at)


def run_is_quiet(run: ForecastExperiment, now: datetime) -> bool:
    if run.active_key != "active" or run.status not in ACTIVE_STATUSES:
        return False
    milestone = ((run.display_summary or {}).get("progress") or {}).get("updated_at")
    activity_at = _aware(datetime.fromisoformat(milestone)) if milestone else _activated_at(run)
    return now - activity_at >= QUIET_AFTER


def _expire_stale(now: datetime) -> None:
    for run in ForecastExperiment.query.options(defer(ForecastExperiment.result)).filter_by(active_key="active"):
        if _activated_at(run) < now - TIMEOUT:
            db.session.execute(
                update(ForecastExperiment)
                .where(ForecastExperiment.id == run.id, ForecastExperiment.active_key == "active")
                .values(status="failed", active_key=None, finished_at=now,
                        error="The run exceeded six hours or was interrupted. Start a new run.")
            )


def _waiting_query():
    return ForecastExperiment.query.filter(
        ForecastExperiment.status == "queued", ForecastExperiment.active_key.is_(None),
    ).order_by(ForecastExperiment.id)


def queue_state() -> dict:
    """The active run and the waiting runs, in the order they will start."""
    return {
        "active": ForecastExperiment.query.filter_by(active_key="active").first(),
        "waiting": _waiting_query().all(),
    }


def sealed_state(extract: ForecastDataExtract) -> dict:
    """Find research evaluation ranges overlapping this window across saved extracts.

    Frozen cohort runs are not counted: they score the fixed live specification and select nothing.
    """
    from .forecast_cohort import matches_frozen_settings
    from .tuning_config import SEALED_TEST_WEEKS, sealed_window

    start, end = sealed_window(extract.captured_at.date())
    runs = ForecastExperiment.query.with_entities(
        ForecastExperiment.id, ForecastExperiment.extract_id, ForecastExperiment.status,
        ForecastExperiment.display_summary["settings"].label("settings"),
    ).filter_by(kind="tuning").order_by(ForecastExperiment.id)
    overlaps, cohort = [], []
    for run in runs:
        settings = run.settings or {}
        if matches_frozen_settings(settings):
            if run.extract_id == extract.id:
                cohort.append(run.id)
            continue
        if run.status not in (*ACTIVE_STATUSES, "completed"):
            continue
        first, last = settings.get("evaluation_start"), settings.get("evaluation_end")
        if first and last and date.fromisoformat(first) <= end and date.fromisoformat(last) >= start:
            overlaps.append({"id": run.id, "extract_id": run.extract_id, "status": run.status})
    return {
        "start": start, "end": end, "explore_end": start - timedelta(days=1),
        "weeks": SEALED_TEST_WEEKS, "overlaps": overlaps, "cohort": cohort,
    }


def _rolling_config(
    extract: ForecastDataExtract, rolling_settings: dict, *, budget: int | None = None, sealed: bool = True,
):
    """Validate the form against the sealed window, then preflight it exactly as the worker will run it."""
    from .tuning_config import RollingSettings, sealed_window

    values = dict(rolling_settings)
    start, end = sealed_window(extract.captured_at.date())
    if sealed and values.get("purpose") == "confirm":
        values["evaluation_start"], values["evaluation_end"] = start.isoformat(), end.isoformat()
    if budget is not None:
        values["fit_budget"] = str(budget)
    config = RollingSettings.parse(values)
    if sealed and config.purpose == "explore" and config.evaluation_end >= start:
        raise ValueError(
            f"Exploratory evaluation must end by {(start - timedelta(days=1)).isoformat()}: "
            f"{start.isoformat()} to {end.isoformat()} is the sealed final test. "
            "Use a sealed confirmation run to score your shortlist there."
        )
    return config


def _rolling_plan(extract, config, events, event_types):
    from scripts.rolling_model_tuning import prepare_evaluation

    weeks, _ = _target_weeks(extract, config, tuple(events))
    return prepare_evaluation(
        weeks, extract.captured_at.date(), config, tuple(events), event_types,
        customer_rows=_aggregation_observations(extract, config), period=extract.order_period,
    )


def estimate_rolling(extract_id: int, identity: str, rolling_settings: dict, event_types: frozenset[str]) -> dict:
    """Fit counts for a draft configuration, without saving or queueing anything."""
    from .tuning_config import MAX_FITS

    extract = db.session.get(ForecastDataExtract, extract_id)
    if extract is None or extract.capture_identity != identity:
        raise NotFoundError("The saved VA05 extract does not exist or has changed.")
    if not research_allowed(extract):
        raise ValidationError("Production research requires a LIVE extract.")
    try:
        draft = _rolling_config(extract, rolling_settings)
        config = _rolling_config(extract, rolling_settings, budget=MAX_FITS)
        plan = _rolling_plan(extract, config, snapshot_events(), event_types)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    finally:
        db.session.rollback()
    by_model = {
        config.label(model): sum(
            len(config.candidates(model)) * len(fold.tuning) + 2 * len(fold.evaluation) for fold in plan.folds
        ) + 1
        for model in config.models
    }
    components = plan.fit_count - sum(by_model.values())
    if components:
        by_model["Customer/group components and split forecast"] = components
    previous = next((
        run for run in ForecastExperiment.query.options(defer(ForecastExperiment.result))
        .filter_by(kind="tuning", status="completed")
        .order_by(ForecastExperiment.id.desc()).limit(20)
        if (run.display_summary or {}).get("settings", {}).get("models") and run.finished_at
        and (run.display_summary or {}).get("fit_upper_bound")
    ), None)
    return {
        "fits": plan.fit_count, "budget": draft.fit_budget, "within_budget": plan.fit_count <= draft.fit_budget,
        "by_model": by_model, "purpose": config.purpose,
        "evaluation": [config.evaluation_start.isoformat(), config.evaluation_end.isoformat()],
        "folds": [
            {"year": fold.year, "tuning_origins": len(fold.tuning), "evaluation_origins": len(fold.evaluation)}
            for fold in plan.folds
        ],
        "previous": None if previous is None else {
            "id": previous.id, "fits": previous.display_summary["fit_upper_bound"],
            "minutes": round((_aware(previous.finished_at) - _activated_at(previous)).total_seconds() / 60, 1),
        },
    }


def start_experiment(
    extract_id: int, identity: str, user_id: int | None, *, kind: str = "comparison",
    shutdown_periods: tuple[tuple[date, date], ...] = (),
    event_types: frozenset[str] = frozenset(),
    rolling_settings: dict | None = None, research: bool = False,
) -> ForecastExperiment:
    """Save a run. Research runs respect the sealed final-test window and wait in a queue when busy;
    other runs (comparisons, the frozen cohort) need the active slot immediately."""
    if kind not in ("comparison", "tuning"):
        raise ValidationError("Choose a valid experiment type.")
    if any(start > end for start, end in shutdown_periods):
        raise ValidationError("A shutdown start date must not be after its end date.")
    if not event_types.issubset({"shutdown", "promotion"}) or (kind != "tuning" and event_types):
        raise ValidationError("Choose valid business event features for tuning.")
    extract = _lock_extract(extract_id, identity)
    external_worker = current_app.config["APP_ENVIRONMENT"] == "production"
    if external_worker and not (research and kind == "tuning" and rolling_settings and research_allowed(extract)):
        db.session.rollback()
        raise ValidationError("Production accepts only rolling research on a LIVE extract.")
    if not REQUIRED_FIELDS.issubset(extract.source_settings.get("fields", ())):
        db.session.rollback()
        raise ValidationError("This extract does not contain the fields needed for weekly GBP.")
    events = snapshot_events() if kind == "tuning" else []
    sealed = None
    if rolling_settings is not None:
        if kind != "tuning":
            raise ValidationError("Rolling settings are only supported for tuning.")
        try:
            config = _rolling_config(extract, rolling_settings, sealed=research)
            _rolling_plan(extract, config, events, event_types)
        except ValueError as exc:
            db.session.rollback()
            raise ValidationError(str(exc)) from exc
        rolling_settings = config.as_dict()
        if research:
            state = sealed_state(extract)
            sealed = {
                "start": state["start"].isoformat(), "end": state["end"].isoformat(), "weeks": state["weeks"],
                "earlier_runs": [item["id"] for item in state["overlaps"]],
            }
    now = datetime.now(timezone.utc)
    if not external_worker:
        _expire_stale(now)
    db.session.flush()
    if research and rolling_settings is not None:
        waiting = _waiting_query().count()
        busy = external_worker or waiting or ForecastExperiment.query.filter_by(active_key="active").first() is not None
        if busy and waiting >= MAX_QUEUED:
            db.session.rollback()
            raise ValidationError(f"The research queue is full ({MAX_QUEUED} waiting). Cancel or wait for a run.")
    else:
        busy = False
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, requested_by_id=user_id,
        requested_at=now, status="queued", active_key=None if busy else "active",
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
            **({"schema": "rolling-v1", "settings": rolling_settings, "sealed_test": sealed}
               if rolling_settings is not None else {}),
        } if kind == "tuning" else None,
    )
    db.session.add(run)
    try:
        db.session.flush()
        db.session.add(AuditLog(
            user_id=user_id, action="forecast_experiment_started",
            resource="forecast_data_extract",
            details=json.dumps({
                "extract_id": extract.id, "experiment_id": run.id, "kind": kind, "queued": bool(busy),
            }),
        ))
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if (
            constraint == "forecast_experiments_active_key_key"
            or str(exc.orig) == "UNIQUE constraint failed: forecast_experiments.active_key"
        ):
            if research:
                raise ValidationError("Another run took the research slot at the same moment. Submit again to queue it.") from exc
            raise ValidationError("Another model experiment is already running. Wait for it to finish.") from exc
        raise
    return run


def claim_next_queued() -> int | None:
    """Give the free active slot to the oldest waiting run; the unique key arbitrates concurrent claims."""
    now = datetime.now(timezone.utc)
    _expire_stale(now)
    db.session.flush()
    if ForecastExperiment.query.filter_by(active_key="active").first() is not None:
        db.session.commit()
        return None
    run = _waiting_query().with_for_update().first()
    if run is None:
        db.session.commit()
        return None
    run.active_key = "active"
    run.display_summary = {**(run.display_summary or {}), "activated_at": now.isoformat()}
    run_id = run.id
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    return run_id


def dispatch_queue(app) -> None:
    if app.config["APP_ENVIRONMENT"] == "production":
        return  # Only the dedicated worker may claim LIVE research.
    run_id = claim_next_queued()
    if run_id is not None:
        launch_experiment(app, run_id)


@click.command("forecast-research-worker")
@click.option("--once", is_flag=True, help="Process at most one waiting run and exit.")
@with_appcontext
def research_worker(once: bool) -> None:
    """Fit queued LIVE research synchronously, outside the web and scheduler processes."""
    app = current_app._get_current_object()
    if app.config["APP_ENVIRONMENT"] != "production":
        raise click.ClickException("The research worker requires FLASK_ENV=production.")
    if not dependencies_available():
        raise click.ClickException("Install requirements-forecasting.txt before starting the research worker.")
    while True:
        with app.app_context():
            run_id = claim_next_queued()
        if run_id is not None:
            click.echo(f"Processing research run {run_id}.")
            try:
                _execute_experiment(app, run_id)
            except KeyboardInterrupt:
                db.session.execute(
                    update(ForecastExperiment)
                    .where(ForecastExperiment.id == run_id, ForecastExperiment.active_key == "active",
                           ForecastExperiment.status.in_(("queued", "running")))
                    .values(status="failed", active_key=None, finished_at=datetime.now(timezone.utc),
                            error="The research worker stopped during this run. Revise and resubmit it.")
                )
                _acknowledge_cancellation(run_id)
                db.session.commit()
                return
        if once:
            return
        if run_id is None:
            time.sleep(10)


def cancel_run(run: ForecastExperiment, user, reason: str, *, release: bool, confirmed: bool) -> str:
    if run.kind != "tuning" or run.status not in ACTIVE_STATUSES:
        raise ValidationError("Only queued or active research runs can be cancelled.")
    reason = reason.strip()
    if len(reason) > 1000:
        raise ValidationError("Keep the cancellation reason to 1,000 characters or fewer.")
    now = datetime.now(timezone.utc)
    summary = run.display_summary or {}
    cancellation = dict(summary.get("cancellation") or {})
    conditions = [
        ForecastExperiment.id == run.id, ForecastExperiment.status == run.status,
        ForecastExperiment.active_key == run.active_key,
    ]
    if release:
        if not confirmed or not run_is_quiet(run, now):
            raise ValidationError("Release only a quiet run after confirming its worker has stopped.")
        conditions.append(
            ForecastExperiment.display_summary["progress"]["updated_at"].as_string()
            == (summary.get("progress") or {}).get("updated_at")
        )
        cancellation.update(released=True, release_reason=reason)
        action, status = "forecast_experiment_released", "cancelled"
    elif run.status == "cancelling":
        raise ValidationError("Cancellation has already been requested for this run.")
    else:
        cancellation["reason"] = reason
        if run.status == "running":
            action, status = "forecast_experiment_cancel_requested", "cancelling"
        else:
            action, status = "forecast_experiment_cancelled", "cancelled"
    terminal = {"active_key": None, "finished_at": now} if status == "cancelled" else {}
    changed = db.session.execute(update(ForecastExperiment).where(*conditions).values(
        status=status, display_summary={**summary, "cancellation": cancellation}, **terminal,
    )).rowcount
    if changed != 1:
        raise ValidationError("The run's state changed. Check its current status before trying again.")
    db.session.add(AuditLog(
        user_id=user.id, action=action, resource="forecast_experiment",
        details=json.dumps({"experiment_id": run.id, "reason": reason}),
    ))
    db.session.commit()
    return status


def _acknowledge_cancellation(run_id: int) -> None:
    db.session.execute(
        update(ForecastExperiment)
        .where(ForecastExperiment.id == run_id, ForecastExperiment.status == "cancelling")
        .values(status="cancelled", active_key=None, finished_at=datetime.now(timezone.utc))
    )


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


def shortlist_options(result: dict) -> dict:
    """Keep the evaluated recipe distinct from the last fold's selected parameters."""
    from .tuning_config import CORE_MODELS, base_model, method_labels, model_grid, valid_model_key

    settings = result.get("settings") or {}
    scores = {
        row["model"]: row for row in result.get("scores", [])
        if row["group"] == "Overall" and row["variant"] == "Tuned" and row["pairs"]
    }
    latest = {row["model"]: row for row in result.get("selections", []) if not row.get("stream")}
    options = {}
    for key, name in method_labels(settings).items():
        if key in CORE_MODELS or not valid_model_key(key) or key not in scores or key not in latest:
            continue
        grid = model_grid(settings.get("search", {}), key)
        selected = latest[key]["selected"]
        if not isinstance(grid, dict) or not grid or not grid.keys() <= selected.keys():
            continue
        options[key] = {
            "name": name, "base": base_model(key), "recipe": grid,
            "fixed": {param: [selected[param]] for param in grid},
            "year": latest[key]["year"], "wape": scores[key]["wape"], "mae": scores[key]["mae"],
            "events": result.get("event_types", []),
        }
    return options


def update_shortlist(run: ForecastExperiment, values, user) -> None:
    result = run.result or {}
    if run.kind != "tuning" or run.status != "completed" or result.get("schema") != "rolling-v1":
        raise ValidationError("Shortlist only completed rolling experiments.")
    key = values.get("model", "")
    action = values.get("action", "")
    saved = dict(result.get("shortlist", {}))
    if action == "remove" and key in saved:
        del saved[key]
    elif action == "save" and key not in saved:
        option = shortlist_options(result).get(key)
        reason = values.get("reason", "").strip()
        if not option:
            raise ValidationError("Choose a scored research configuration from this run.")
        if not reason or len(reason) > 500:
            raise ValidationError("Enter a shortlist reason of up to 500 characters.")
        saved[key] = {**option, "reason": reason, "recorded_at": datetime.now(timezone.utc).isoformat()}
    else:
        raise ValidationError("This shortlist has changed. Review the saved configurations.")
    run.result = {**result, "shortlist": saved}
    run.display_summary = {**(run.display_summary or _display_summary(result)), "shortlist": saved}
    db.session.add(AuditLog(
        user_id=user.id, action="forecast_experiment_shortlist", resource="forecast_experiment",
        details=json.dumps({"experiment_id": run.id, "model": key, "action": action}),
    ))
    db.session.commit()


def research_shortlist() -> list[dict]:
    runs = ForecastExperiment.query.with_entities(
        ForecastExperiment.id, ForecastExperiment.extract_id, ForecastExperiment.display_summary["shortlist"],
    ).filter_by(kind="tuning", status="completed").order_by(ForecastExperiment.id.desc())
    if current_app.config["APP_ENVIRONMENT"] == "production":
        runs = runs.join(ForecastDataExtract, ForecastDataExtract.id == ForecastExperiment.extract_id).filter(
            ForecastDataExtract.source_settings["capture_environment"].as_string() == "production",
        )
    return [
        {**item, "run_id": run_id, "extract_id": extract_id, "model": key}
        for run_id, extract_id, saved in runs
        for key, item in (saved or {}).items()
    ]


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


def champion_challenger(result: dict, summary: dict | None) -> dict | None:
    """Compare the best live-method replica with the best research alternative on identical pairs.

    The Default variant of each live model reproduces the specification the Weekly forecast issues,
    so the headline answers "would changing the live forecast have helped?", not just "beats last year?".
    """
    from .evaluation_diagnostics import paired_block_wape_interval
    from .tuning_config import live_variants

    if not summary or not result:
        return None
    live = live_variants(result.get("settings") or {}, result.get("event_types") or [])
    methods = [item for item in summary["methods"] if item["wape"] is not None]
    champion = next((item for item in methods if (item["model"], item["variant"]) in live), None)
    if champion is None:
        return None
    unchanged = set()
    live_models = {model for model, variant in live if variant == "Default"}
    for model in live_models & {item["model"] for item in result.get("selections", []) if "stream" not in item}:
        folds = [item for item in result["selections"] if item["model"] == model and "stream" not in item]
        if folds and all(item["candidates"] and item["selected"] == item["candidates"][0]["settings"] for item in folds):
            unchanged.add(model)
    challenger = next((
        item for item in methods
        if (item["model"], item["variant"]) not in live and item["variant"] != "Default"
        and not (item["variant"] == "Tuned" and item["model"] in unchanged)
    ), None)
    interval = None
    if challenger is not None:
        interval = paired_block_wape_interval(
            result.get("predictions", []), challenger["model"], challenger["variant"],
            reference=(champion["model"], champion["variant"]),
        )
    verdict = "none"
    if interval and interval.get("ci_high") is not None:
        verdict = (
            "challenger" if interval["ci_high"] < 0 else "champion" if interval["ci_low"] > 0 else "unclear"
        )
    elif interval and interval.get("difference") is not None:
        verdict = "too_short"
    return {
        "champion": champion, "champion_label": live[(champion["model"], champion["variant"])],
        "challenger": challenger, "interval": interval, "verdict": verdict,
        "live": [{"model": model, "variant": variant, "label": label} for (model, variant), label in live.items()],
        "unchanged": sorted(unchanged),
    }


def _display_summary(result: dict | None) -> dict:
    """Keep the tuning log's display data separate from large prediction payloads."""
    result = result or {}
    return {
        "settings": result.get("settings") or {},
        "decision": result.get("decision"),
        "decision_history": result.get("decision_history") or [],
        "shortlist": result.get("shortlist", {}),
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


class _RunStopped(Exception):
    """The worker no longer has a running experiment to update."""


def _execute_experiment(app, run_id: int) -> None:
    with app.app_context():
        kind = "comparison"
        try:
            claimed = db.session.execute(
                update(ForecastExperiment)
                .where(ForecastExperiment.id == run_id, ForecastExperiment.status == "queued",
                       ForecastExperiment.active_key == "active")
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
            if app.config["APP_ENVIRONMENT"] == "production" and not (
                research_allowed(extract) and run.kind == kind == "tuning"
                and run.result.get("schema") == "rolling-v1" and run.result.get("sealed_test")
            ):
                raise ValueError("The LIVE worker only accepts rolling research on a LIVE extract.")
            if (run.result or {}).get("schema") == "rolling-v1":
                summary = dict(run.display_summary or {})

                def report_progress(message: str, completed: int, total: int) -> None:
                    summary["progress"] = {
                        "message": message, "completed": completed, "total": total,
                        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    }
                    updated = db.session.execute(
                        update(ForecastExperiment)
                        .where(ForecastExperiment.id == run_id, ForecastExperiment.status == "running")
                        .values(display_summary=summary)
                    ).rowcount
                    db.session.commit()
                    if updated != 1:
                        raise _RunStopped

                report_progress("Preparing evaluation data", 0, 0)
                result = _rolling_result_for_extract(
                    extract, run.result["settings"], tuple(run.result["events"]),
                    frozenset(run.result["event_types"]),
                    progress=report_progress,
                )
                if run.result.get("sealed_test"):
                    result["sealed_test"] = run.result["sealed_test"]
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
                        display_summary=_completed_summary(run, result) if kind == "tuning" else None)
            )
            db.session.commit()
        except _RunStopped:
            db.session.rollback()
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
        try:
            _acknowledge_cancellation(run_id)
            db.session.commit()
            dispatch_queue(app)
        except Exception:
            db.session.rollback()
            logger.exception("Could not start the next queued forecast experiment")


def _completed_summary(run: ForecastExperiment, result: dict) -> dict:
    summary = _display_summary(result)
    previous = run.display_summary or {}
    if previous.get("activated_at"):
        summary["activated_at"] = previous["activated_at"]
    if result.get("fit_upper_bound") is not None:
        summary["fit_upper_bound"] = result["fit_upper_bound"]
    return summary


def launch_experiment(app, run_id: int) -> None:
    threading.Thread(
        target=_execute_experiment, args=(app, run_id),
        name=f"forecast-experiment-{run_id}", daemon=True,
    ).start()


def _rolling_result_for_extract(
    extract: ForecastDataExtract, settings: dict, events: tuple[dict, ...], event_types: frozenset[str],
    *, progress: Callable[[str, int, int], None] | None = None,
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
    captured, period = extract.captured_at.date(), extract.order_period
    customer_rows = _aggregation_observations(extract, config)
    if current_app.config["APP_ENVIRONMENT"] == "production":
        # Release the read transaction before fitting, which can take hours.
        db.session.rollback()
    result = rolling_model_tuning.run_evaluation(
        weeks, captured, config, events, event_types, customer_rows=customer_rows, period=period, progress=progress,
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
    versions = {}
    if any(tuning_config.base_model(model) == "auto_arima" for model in config.models):
        versions["pmdarima"] = importlib.metadata.version("pmdarima")
    return {
        "kind": "tuning", "analysis_rules": RULES, "python": platform.python_version(),
        "scikit_learn": weekly_model_comparison.sklearn_version,
        "statsmodels": weekly_model_comparison.statsmodels_version, **versions,
        "code_sha256": before, "completed_weeks": len(weeks), "target": target, **result,
    }
