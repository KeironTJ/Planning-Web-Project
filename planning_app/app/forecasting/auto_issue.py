"""Unattended Monday issue of the `Weekly forecast` cohort by the always-on application.

On a Monday (UTC) at or after FORECAST_AUTO_ISSUE_HOUR, once today's open and closed sales
imports have succeeded, one worker claims the day, saves the VA05 extract from 1 January
2021 through today and issues the forecast from it. A missed Monday is left as a gap.
"""

import logging
import threading
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy.exc import IntegrityError

from app.admin.models import SystemSetting
from app.core.exceptions import ValidationError
from app.extensions import db

logger = logging.getLogger(__name__)

CLAIM_KEY = "forecast_auto_issue_day"
STATUS_KEY = "forecast_auto_issue_status"
DATA_START = date(2021, 1, 1)
SALES_IMPORTS = ("epicor_sales_open", "epicor_sales_closed")


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def is_due(app, now: datetime) -> bool:
    return bool(app.config.get("FORECAST_AUTO_ISSUE")) and now.weekday() == 0 and (
        now.hour >= int(app.config.get("FORECAST_AUTO_ISSUE_HOUR", 6))
    )


def sales_refreshed(day: date) -> bool:
    """Both VA05 sales imports have succeeded since midnight UTC."""
    from app.sales.orders.models import ImportBatch

    return all(
        ImportBatch.query.filter(
            ImportBatch.import_type == import_type,
            ImportBatch.status == ImportBatch.STATUS_SUCCESS,
            ImportBatch.uploaded_at >= _day_start(day),
        ).first() is not None
        for import_type in SALES_IMPORTS
    )


def claim(day: date) -> bool:
    """Atomically claim the day so only one worker issues it."""
    if db.session.get(SystemSetting, CLAIM_KEY) is None:
        try:
            db.session.add(SystemSetting(
                key=CLAIM_KEY, value="", description="Last Monday claimed for the automatic forecast issue",
            ))
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
    claimed = SystemSetting.query.filter(
        SystemSetting.key == CLAIM_KEY, SystemSetting.value != day.isoformat(),
    ).update({SystemSetting.value: day.isoformat()}, synchronize_session=False)
    db.session.commit()
    return claimed == 1


def issue_today(day: date) -> str:
    """Save today's extract and issue from it; return a short status message."""
    from .data_quality import save_va05_extract
    from .experiments import dependencies_available
    from .model_comparison import COHORT, issue
    from .models import ForecastIssuedPrediction

    if not dependencies_available():
        raise ValidationError("Forecasting dependencies (scikit-learn, statsmodels) are not installed.")
    if ForecastIssuedPrediction.query.filter(
        ForecastIssuedPrediction.cohort == COHORT,
        ForecastIssuedPrediction.issued_at >= _day_start(day),
        ForecastIssuedPrediction.issued_at < _day_start(day + timedelta(days=1)),
    ).first():
        return f"{COHORT} was already issued today; nothing to do."
    extract = save_va05_extract(None, period=(DATA_START, day))
    entries = issue(extract, None)
    return f"Issued {len(entries)} {COHORT} values from {extract.reference}."


def _record(message: str) -> None:
    SystemSetting.set(
        STATUS_KEY, message[:500], description="Result of the latest automatic forecast issue",
    )
    db.session.commit()


def _run(app, day: date) -> None:
    with app.app_context():
        stamp = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")
        try:
            message = issue_today(day)
            logger.info("Automatic forecast issue: %s", message)
        except Exception as exc:
            db.session.rollback()
            logger.exception("Automatic forecast issue failed")
            message = f"Failed: {exc}"
        try:
            _record(f"{stamp}: {message}")
        except Exception:
            db.session.rollback()
            logger.exception("Could not record the automatic forecast issue result")


def run_if_due(app, now: datetime | None = None) -> bool:
    """Called each scheduler tick; starts the issue in a thread when due. Returns True if started."""
    now = now or datetime.now(timezone.utc)
    if not is_due(app, now):
        return False
    with app.app_context():
        try:
            if not sales_refreshed(now.date()) or not claim(now.date()):
                return False
        except Exception:
            db.session.rollback()
            logger.exception("Automatic forecast issue: claim check failed")
            return False
    threading.Thread(
        target=_run, args=(app, now.date()), daemon=True, name="forecast-auto-issue",
    ).start()
    logger.info("Automatic forecast issue started for %s", now.date().isoformat())
    return True


def last_status() -> str:
    return SystemSetting.get(STATUS_KEY, "")
