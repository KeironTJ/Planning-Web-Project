"""Compare the latest prospectively issued forecasts with saved actual weeks."""

from collections import defaultdict
from datetime import timezone

from .models import ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction
from .weekly_intake import REQUIRED_FIELDS, explore_intake_history, score_forecasts


def build_forecast_monitoring(actual_extract: ForecastDataExtract) -> dict:
    """Score only completed, observed, unflagged actual weeks from one saved extract."""
    entries = ForecastIssuedPrediction.query.order_by(
        ForecastIssuedPrediction.issued_at.desc(),
        ForecastIssuedPrediction.id.desc(),
    ).all()
    latest = {}
    for entry in entries:
        issued_at = entry.issued_at
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=timezone.utc)
        if issued_at.date() >= entry.target_week_start:
            continue
        latest.setdefault((entry.method, entry.target_week_start), entry)

    fields_available = REQUIRED_FIELDS.issubset(actual_extract.source_settings.get("fields", ()))
    actual_weeks = {}
    if fields_available:
        rows = ForecastDataRecord.query.filter_by(
            extract_id=actual_extract.id,
        ).with_entities(ForecastDataRecord.data).yield_per(500)
        history = explore_intake_history(
            (data for (data,) in rows),
            actual_extract.captured_at.date(),
            period=actual_extract.order_period,
        )
        actual_weeks = {week.start: week for week in history.weeks}

    details = []
    pairs_by_method = defaultdict(list)
    counts_by_method = defaultdict(lambda: {"recorded": 0, "scored": 0, "pending": 0, "excluded": 0})
    for (method, _), entry in sorted(
        latest.items(), key=lambda item: (item[0][1], item[0][0]),
    ):
        counts = counts_by_method[method]
        counts["recorded"] += 1
        week = actual_weeks.get(entry.target_week_start)
        actual = None
        error = None
        if not fields_available:
            status = "Required GBP fields missing from actual extract"
            counts["excluded"] += 1
        elif week is None:
            status = "No actual week in selected extract"
            counts["pending"] += 1
        elif week.partial:
            status = "Target week is incomplete at extract capture"
            counts["pending"] += 1
        elif week.exceptions:
            status = "Quality-flagged week; excluded from scores"
            counts["excluded"] += 1
        elif week.net_gbp is None:
            status = "No usable actual value (not zero)"
            counts["excluded"] += 1
        else:
            actual = week.net_gbp
            error = entry.forecast_gbp - actual
            status = "Scored"
            counts["scored"] += 1
            pairs_by_method[method].append((entry.forecast_gbp, actual))
        details.append({
            "method": method,
            "target_week_start": entry.target_week_start,
            "forecast_gbp": entry.forecast_gbp,
            "actual_gbp": actual,
            "error_gbp": error,
            "status": status,
            "issued_at": entry.issued_at,
            "extract_hash": entry.extract_hash,
            "source_extract_id": entry.extract_id,
            "experiment_id": entry.experiment_id,
        })

    summaries = []
    for method, counts in sorted(counts_by_method.items()):
        score = score_forecasts(pairs_by_method[method])
        summaries.append({
            "method": method,
            **counts,
            "mae": score.mae if score else None,
            "wape": score.wape if score else None,
            "bias": score.bias if score else None,
        })
    return {
        "entries": details,
        "summaries": summaries,
        "fields_available": fields_available,
    }
