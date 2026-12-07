"""Compare the latest prospectively issued forecasts with saved actual weeks."""

from collections import defaultdict
from datetime import timedelta, timezone
import math
import random

from .evaluation_diagnostics import quantile
from .models import ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction
from .weekly_intake import (
    REQUIRED_FIELDS, explore_intake_history, financial_year_start, score_forecasts,
)

BOOTSTRAP_BLOCK_WEEKS = 8
BOOTSTRAP_RESAMPLES = 2000
MIN_PAIRED_WEEKS = 52


def _normalized_method(method: str) -> str:
    return "-".join(method.casefold().replace("_", " ").split())


def _paired_wape_interval(scored_by_method: dict) -> dict | None:
    """Compare the named prospective cohort using paired calendar-week blocks."""
    methods = {_normalized_method(method): method for method in scored_by_method}
    candidate_name = methods.get("combined")
    benchmark_name = methods.get("same-week-last-year")
    if candidate_name is None or benchmark_name is None:
        return None

    candidate = scored_by_method[candidate_name]
    benchmark = scored_by_method[benchmark_name]
    common_targets = sorted(candidate.keys() & benchmark.keys())
    lead_mismatch_weeks = sum(
        candidate[target][2] != benchmark[target][2] for target in common_targets
    )
    paired_targets = [
        target for target in common_targets
        if candidate[target][2] == benchmark[target][2]
    ]
    paired = [
        (
            target, candidate[target][0], benchmark[target][0],
            candidate[target][1], candidate[target][2],
        )
        for target in paired_targets
    ]
    result = {
        "candidate_method": candidate_name,
        "benchmark_method": benchmark_name,
        "paired_weeks": len(paired),
        "issue_lead_days": None,
        "lead_mismatch_weeks": lead_mismatch_weeks,
        "candidate_wape": None,
        "benchmark_wape": None,
        "difference": None,
        "ci_low": None,
        "ci_high": None,
        "resamples": 0,
        "reason": None,
    }

    if lead_mismatch_weeks:
        result["reason"] = (
            f"{lead_mismatch_weeks} shared target week(s) were issued at different "
            "leads; the paired interval requires the same lead for both methods."
        )
        return result
    if not paired:
        result["reason"] = "No identical eligible target weeks are available."
        return result

    issue_leads = {lead_days for _, _, _, _, lead_days in paired}
    if len(issue_leads) != 1:
        result["reason"] = (
            "The paired interval requires one fixed issue lead across the cohort."
        )
        return result
    result["issue_lead_days"] = issue_leads.pop()

    actual_volume = sum(abs(actual) for _, _, _, actual, _ in paired)
    if not actual_volume:
        result["reason"] = "Paired weeks have no positive actual GBP volume."
        return result

    candidate_error = sum(abs(forecast - actual) for _, forecast, _, actual, _ in paired)
    benchmark_error = sum(abs(forecast - actual) for _, _, forecast, actual, _ in paired)
    result.update(
        candidate_wape=100 * candidate_error / actual_volume,
        benchmark_wape=100 * benchmark_error / actual_volume,
        difference=100 * (candidate_error - benchmark_error) / actual_volume,
    )

    paired_targets = [item[0] for item in paired]
    financial_year_covered = False
    for year in range(paired_targets[0].year - 1, paired_targets[-1].year + 1):
        year_start = financial_year_start(year)
        year_end = financial_year_start(year + 1)
        first_week_start = year_start
        last_week_start = year_end - timedelta(weeks=1)
        eligible_in_year = [
            target for target in paired_targets if year_start <= target < year_end
        ]
        if (
            len(eligible_in_year) >= MIN_PAIRED_WEEKS
            and eligible_in_year[0] == first_week_start
            and eligible_in_year[-1] == last_week_start
        ):
            financial_year_covered = True
            break
    if not financial_year_covered:
        result["reason"] = (
            "The interval requires at least 52 paired eligible target weeks spanning "
            "a full financial year."
        )
        return result

    span_weeks = (paired_targets[-1] - paired_targets[0]).days // 7 + 1
    by_target = {
        target: (
            float(abs(candidate_forecast - actual)),
            float(abs(benchmark_forecast - actual)),
            float(abs(actual)),
        )
        for target, candidate_forecast, benchmark_forecast, actual, _ in paired
    }
    prefix = [(0, 0, 0)]
    for offset in range(span_weeks):
        target = paired_targets[0] + timedelta(weeks=offset)
        values = by_target.get(target, (0, 0, 0))
        previous = prefix[-1]
        prefix.append(tuple(previous[index] + values[index] for index in range(3)))

    blocks_per_sample = math.ceil(span_weeks / BOOTSTRAP_BLOCK_WEEKS)
    rng = random.Random(42)
    differences = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        candidate_total = benchmark_total = sampled_actual = 0
        for _ in range(blocks_per_sample):
            start = rng.randrange(span_weeks - BOOTSTRAP_BLOCK_WEEKS + 1)
            end = start + BOOTSTRAP_BLOCK_WEEKS
            candidate_total += prefix[end][0] - prefix[start][0]
            benchmark_total += prefix[end][1] - prefix[start][1]
            sampled_actual += prefix[end][2] - prefix[start][2]
        if sampled_actual:
            differences.append(100 * (candidate_total - benchmark_total) / sampled_actual)

    if differences:
        result.update(
            ci_low=quantile(differences, 0.025),
            ci_high=quantile(differences, 0.975),
            resamples=len(differences),
        )
    else:
        result["reason"] = "Bootstrap resamples contained no usable actual volume."
    return result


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
        issue_lead_days = (entry.target_week_start - issued_at.date()).days
        latest.setdefault(
            (entry.method, entry.target_week_start), (entry, issue_lead_days),
        )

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
    scored_by_method = defaultdict(dict)
    counts_by_method = defaultdict(lambda: {"recorded": 0, "scored": 0, "pending": 0, "excluded": 0})
    for (method, _), (entry, issue_lead_days) in sorted(
        latest.items(), key=lambda item: (item[0][1], item[0][0]),
    ):
        counts = counts_by_method[method]
        counts["recorded"] += 1
        method_scores = scored_by_method[method]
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
            method_scores[entry.target_week_start] = (
                entry.forecast_gbp, actual, issue_lead_days,
            )
        details.append({
            "method": method,
            "target_week_start": entry.target_week_start,
            "forecast_gbp": entry.forecast_gbp,
            "actual_gbp": actual,
            "error_gbp": error,
            "status": status,
            "issued_at": entry.issued_at,
            "issue_lead_days": issue_lead_days,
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
        "paired_comparison": _paired_wape_interval(scored_by_method),
        "fields_available": fields_available,
    }
