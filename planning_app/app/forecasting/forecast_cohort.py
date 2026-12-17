"""Frozen first prospective cohort: weekly company GBP, Combined against same week last year.

The settings below are the Series C5a configuration (run 26 on DEV-12). Each Monday a
rolling run with exactly these settings is started on that morning's extract, then both
methods' outlooks are issued from that one run. Only the evaluation end, run name and
question change between issues; any other change needs a new, separately named cohort.
"""

import json
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy.orm import defer

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.extensions import db

from .models import ForecastDataExtract, ForecastExperiment, ForecastIssuedPrediction
from .tuning_config import DEFAULT_INCLUDED_METHODS

COHORT_NAME = "P1-GBP-weekly-v1"
COHORT_METHODS = {"combined": "Combined", "seasonal_naive": "same-week-last-year"}
PRIMARY_LEAD_DAYS = 7
REPORTED_LEAD_DAYS = (7, 28, 77)
ACCURACY_BAND = Decimal("0.10")
MIN_WITHIN_BAND_PERCENT = 35
VARIABLE_SETTINGS = frozenset({"evaluation_end", "name", "question"})
FROZEN_SETTINGS = {
    "training_start": "2021-01-04",
    "tuning_start": "2023-01-02",
    "evaluation_start": "2024-01-01",
    "window": "expanding",
    "window_weeks": 104,
    "horizon": 12,
    "retrain_every": 4,
    "tuning_retrain_every": 4,
    "metric": "wape",
    "fit_budget": 10000,
    "models": [
        "regression", "gradient_boosting_lag1", "gradient_boosting_lag1_seasonal",
        "gradient_boosting_lag1_year_start",
    ],
    "included_methods": list(DEFAULT_INCLUDED_METHODS),
    "search": {
        "regression": {"fit_intercept": [True, False]},
        "arima": {"order": [[1, 1, 0], [0, 1, 1]], "trend": ["n"]},
        "boosting": {
            "n_estimators": [30, 100], "learning_rate": [0.05],
            "max_depth": [2], "min_samples_leaf": [3],
        },
    },
    "segmentation_model": "",
    "scope": "company",
    "scope_keys": [],
    "review_periods": [
        {"label": "Winter", "start": "12-01", "end": "02-29", "recurring": True},
        {"label": "Spring", "start": "03-01", "end": "05-31", "recurring": True},
        {"label": "Summer", "start": "06-01", "end": "08-31", "recurring": True},
        {"label": "Autumn", "start": "09-01", "end": "11-30", "recurring": True},
    ],
    "aggregation_levels": [],
    "customer_limit": 0,
    "planned_growth": 9.1,
    "shutdown_zero": True,
    "split_customers": ["5000"],
    # Research label only; cohort runs bypass the sealed-test rule because they issue, not research.
    "purpose": "explore",
}
COHORT_DATA_START = date(2021, 1, 1)


def _canonical(settings: dict) -> str:
    # Runs saved before the separate parameter-selection cadence used the evaluation cadence;
    # the research purpose label does not change the forecast.
    settings = {"tuning_retrain_every": settings.get("retrain_every"), **settings}
    settings.setdefault("included_methods", list(DEFAULT_INCLUDED_METHODS))
    return json.dumps(
        {key: value for key, value in settings.items() if key not in VARIABLE_SETTINGS and key != "purpose"},
        sort_keys=True,
    )


def matches_frozen_settings(settings) -> bool:
    return isinstance(settings, dict) and _canonical(settings) == _canonical(FROZEN_SETTINGS)


def frozen_cohort_runs(extract_id: int) -> list[ForecastExperiment]:
    return [
        run for run in ForecastExperiment.query.options(defer(ForecastExperiment.result))
        .filter_by(extract_id=extract_id, kind="tuning")
        .order_by(ForecastExperiment.id.desc()).all()
        if matches_frozen_settings((run.display_summary or {}).get("settings"))
    ]


def _last_completed_sunday(captured_on: date) -> date:
    return captured_on - timedelta(days=captured_on.weekday() + 1)


def cohort_settings(extract: ForecastDataExtract) -> dict:
    captured_on = extract.captured_at.date()
    return {
        **FROZEN_SETTINGS,
        "evaluation_end": _last_completed_sunday(captured_on).isoformat(),
        "name": f"{COHORT_NAME} issue run {captured_on.isoformat()}",
        "question": (
            f"Frozen {COHORT_NAME} settings refitted on the extract captured "
            f"{captured_on.isoformat()}; outlook issued to the prospective cohort."
        ),
    }


def start_cohort_run(extract_id: int, identity: str, user_id: int) -> ForecastExperiment:
    """Queue a rolling run with the frozen cohort settings on the latest saved extract."""
    from .experiments import start_experiment

    latest_id = db.session.query(db.func.max(ForecastDataExtract.id)).scalar()
    if latest_id is None or extract_id != latest_id:
        raise ValidationError("Run the cohort settings only on the latest saved extract.")
    extract = db.session.get(ForecastDataExtract, extract_id)
    return start_experiment(
        extract_id, identity, user_id, kind="tuning", rolling_settings=cohort_settings(extract),
    )


def _gbp(value) -> Decimal:
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            raise ValidationError("A forecast value is outside the supported range.")
        amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValidationError("A forecast value is outside the supported range.") from exc
    if abs(amount) >= Decimal("1000000000000"):
        raise ValidationError("A forecast value is outside the supported range.")
    return amount


def _validated_cohort_run(run_id: int, today: date) -> tuple[ForecastExperiment, ForecastDataExtract]:
    if today.weekday() != 0:
        raise ValidationError("Cohort forecasts are issued on Mondays only.")
    run = db.session.get(ForecastExperiment, run_id)
    result = (run.result or {}) if run else {}
    if (
        run is None or run.status != "completed" or not isinstance(result, dict)
        or result.get("kind") != "tuning" or result.get("schema") != "rolling-v1"
    ):
        raise ValidationError("Choose a completed rolling run.")
    extract = db.session.get(ForecastDataExtract, run.extract_id)
    latest_id = db.session.query(db.func.max(ForecastDataExtract.id)).scalar()
    if extract is None or extract.id != latest_id or extract.content_hash != run.extract_hash:
        raise ValidationError("Issue only from a run on the latest saved extract.")
    if extract.captured_at.date() != today:
        raise ValidationError("Capture the extract on the issue day before issuing the cohort.")
    settings = result.get("settings")
    if (
        not matches_frozen_settings(settings) or result.get("event_types")
        or result.get("shutdown_periods")
    ):
        raise ValidationError(f"The run's settings differ from the frozen {COHORT_NAME} settings.")
    if settings.get("evaluation_end") != _last_completed_sunday(today).isoformat():
        raise ValidationError("The run must evaluate up to the last completed week before capture.")
    return run, extract


def _cohort_outlook(run: ForecastExperiment, today: date) -> list[dict]:
    outlook = []
    for row in run.result.get("forecasts", []):
        target = date.fromisoformat(row["week_start"])
        if target <= today:
            continue
        predictions = row.get("predictions", {})
        amounts = {}
        for model, label in COHORT_METHODS.items():
            if predictions.get(model) is None:
                raise ValidationError(f"The run has no {label} forecast for {target.isoformat()}.")
            amounts[label] = _gbp(predictions[model])
        outlook.append({"target_week_start": target, "amounts": amounts})
    leads = {(row["target_week_start"] - today).days for row in outlook}
    if not set(REPORTED_LEAD_DAYS) <= leads:
        raise ValidationError("The run's outlook does not cover the 7-, 28- and 77-day leads.")
    return outlook


def cohort_outlook(run_id: int, today: date) -> list[dict]:
    """Preview the same validated values that issuing will record."""
    run, _ = _validated_cohort_run(run_id, today)
    return _cohort_outlook(run, today)


def issue_cohort(
    run_id: int, user_id: int, *, now: datetime | None = None,
) -> list[ForecastIssuedPrediction]:
    """Issue Combined and same-week-last-year outlooks from one frozen run, once per Monday."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    run, extract = _validated_cohort_run(run_id, today)
    day_start = datetime.combine(today, time.min, tzinfo=timezone.utc)
    if ForecastIssuedPrediction.query.filter(
        ForecastIssuedPrediction.cohort == COHORT_NAME,
        ForecastIssuedPrediction.issued_at >= day_start,
        ForecastIssuedPrediction.issued_at < day_start + timedelta(days=1),
    ).first():
        raise ValidationError(f"{COHORT_NAME} has already been issued today.")

    entries = []
    for row in _cohort_outlook(run, today):
        for label, amount in row["amounts"].items():
            entries.append(ForecastIssuedPrediction(
                extract_id=extract.id, extract_hash=extract.content_hash, experiment_id=run.id,
                cohort=COHORT_NAME, method=label, target_week_start=row["target_week_start"],
                forecast_gbp=amount, issued_at=now, issued_by_id=user_id,
            ))
    db.session.add_all(entries)
    db.session.flush()
    db.session.add(AuditLog(
        user_id=user_id, action="forecast_cohort_issued", resource="forecast_issued_prediction",
        details=json.dumps({
            "cohort": COHORT_NAME, "experiment_id": run.id, "extract_id": extract.id,
            "extract_hash": extract.content_hash, "entries": len(entries),
            "target_weeks": sorted({entry.target_week_start.isoformat() for entry in entries}),
        }),
    ))
    db.session.commit()
    return entries
