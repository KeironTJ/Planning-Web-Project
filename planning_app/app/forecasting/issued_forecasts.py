"""Append-only logging for prospectively issued weekly forecasts."""

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.extensions import db

from .data_quality import _lock_extract
from .models import ForecastExperiment, ForecastIssuedPrediction


_GBP_VALUE = re.compile(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?\Z")


def save_issued_forecast(
    extract_id: int, values, user_id: int, *, today: date | None = None,
) -> ForecastIssuedPrediction:
    extract = _lock_extract(extract_id, values.get("capture_identity", ""))
    method = values.get("method", "").strip()
    if not method or len(method) > 120:
        raise ValidationError("Enter a forecast method of at most 120 characters.")

    try:
        target_week_start = date.fromisoformat(values.get("target_week_start", ""))
    except ValueError as exc:
        raise ValidationError("Choose a valid target week.") from exc
    today = today or datetime.now(timezone.utc).date()
    if target_week_start.weekday() != 0:
        raise ValidationError("The target must start on a Monday.")
    if target_week_start <= today:
        raise ValidationError("Only record forecasts before the target week starts.")

    raw_amount = values.get("forecast_gbp", "").strip()
    if len(raw_amount) > 20 or not _GBP_VALUE.fullmatch(raw_amount):
        raise ValidationError("Enter a GBP forecast with no more than two decimal places.")
    try:
        amount = Decimal(raw_amount.replace(",", ""))
    except InvalidOperation as exc:
        raise ValidationError("Enter a valid GBP forecast.") from exc
    if not amount.is_finite() or abs(amount) >= Decimal("1000000000000"):
        raise ValidationError("The GBP forecast is outside the supported range.")

    experiment_id = None
    raw_experiment_id = values.get("experiment_id", "").strip()
    if raw_experiment_id:
        try:
            experiment_id = int(raw_experiment_id)
        except ValueError as exc:
            raise ValidationError("Choose a valid experiment run.") from exc
        experiment = db.session.get(ForecastExperiment, experiment_id)
        result = experiment.result or {} if experiment else {}
        if (
            experiment is None
            or experiment.extract_id != extract.id
            or experiment.extract_hash != extract.content_hash
            or experiment.status != "completed"
            or not isinstance(result, dict)
            or result.get("kind") != "tuning"
            or result.get("schema") != "rolling-v1"
        ):
            raise ValidationError("Link only a completed rolling run from this extract.")

    entry = ForecastIssuedPrediction(
        extract_id=extract.id,
        extract_hash=extract.content_hash,
        experiment_id=experiment_id,
        method=method,
        target_week_start=target_week_start,
        forecast_gbp=amount,
        issued_at=datetime.now(timezone.utc),
        issued_by_id=user_id,
    )
    db.session.add(entry)
    db.session.flush()
    db.session.add(AuditLog(
        user_id=user_id,
        action="forecast_issued_prediction_saved",
        resource="forecast_issued_prediction",
        details=json.dumps({
            "forecast_id": entry.id,
            "extract_id": entry.extract_id,
            "extract_hash": entry.extract_hash,
            "experiment_id": entry.experiment_id,
            "method": entry.method,
            "target_week_start": entry.target_week_start.isoformat(),
            "forecast_gbp": str(entry.forecast_gbp),
        }),
    ))
    db.session.commit()
    return entry
