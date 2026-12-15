"""Compare prospectively issued forecasts with saved actual weeks."""

from collections import defaultdict
from datetime import timedelta, timezone
import math
import random

from .business_events import snapshot_events
from .evaluation_diagnostics import quantile
from .experiments import zero_shutdown_weeks
from .forecast_cohort import (
    ACCURACY_BAND, COHORT_NAME, MIN_WITHIN_BAND_PERCENT, PRIMARY_LEAD_DAYS,
)
from .model_comparison import COHORT as WEEKLY_COHORT
from .models import ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction
from .weekly_intake import (
    REQUIRED_FIELDS, explore_intake_history, financial_year, financial_year_start, score_forecasts,
)

BOOTSTRAP_BLOCK_WEEKS = 8
BOOTSTRAP_RESAMPLES = 2000
MIN_PAIRED_WEEKS = 52


def _normalized_method(method: str) -> str:
    return "-".join(method.casefold().replace("_", " ").split())


def _accuracy(pairs: list) -> dict:
    """MAE, WAPE, bias and the share of nonzero-actual weeks within the accuracy band."""
    score = score_forecasts(pairs)
    nonzero = [(forecast, actual) for forecast, actual in pairs if actual]
    within = sum(abs(forecast - actual) <= ACCURACY_BAND * abs(actual) for forecast, actual in nonzero)
    over = sum(forecast - actual > ACCURACY_BAND * abs(actual) for forecast, actual in nonzero)
    return {
        "mae": score.mae if score else None,
        "wape": score.wape if score else None,
        "bias": score.bias if score else None,
        "band_weeks": len(nonzero),
        "within_band": within,
        "within_band_percent": 100 * within / len(nonzero) if nonzero else None,
        "over_band": over,
        "under_band": len(nonzero) - within - over,
        "zero_actual_weeks": len(pairs) - len(nonzero),
    }


def _weekly_waterfall(entries: list[dict]) -> dict:
    """Build per-lead scores and the issue-by-target matrix for the operational cohort."""
    weekly_entries = [entry for entry in entries if entry["cohort"] == WEEKLY_COHORT]
    methods = sorted({entry["method"] for entry in weekly_entries})
    leads = sorted({entry["issue_lead_days"] for entry in weekly_entries})
    by_method_lead = defaultdict(list)
    issue_times = {}
    targets = {}
    for entry in weekly_entries:
        if entry["state"] == "scored":
            by_method_lead[(entry["method"], entry["issue_lead_days"])].append(
                (entry["forecast_gbp"], entry["actual_gbp"])
            )
        issued_at = entry["issued_at"]
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=timezone.utc)
        issue_key = issued_at.astimezone(timezone.utc).isoformat()
        issue_times[issue_key] = issued_at.astimezone(timezone.utc)
        target_key = entry["target_week_start"].isoformat()
        target = targets.setdefault(target_key, {
            "target": target_key, "actual": None, "actual_state": entry["state"],
            "actual_status": entry["status"], "forecasts": {},
        })
        if entry["actual_gbp"] is not None:
            target["actual"] = str(entry["actual_gbp"])
            target["actual_state"] = entry["state"]
            target["actual_status"] = entry["status"]
        target["forecasts"].setdefault(issue_key, {})[entry["method"]] = {
            "value": str(entry["forecast_gbp"]),
            "lead": entry["issue_lead_days"],
        }

    date_counts = defaultdict(int)
    for issued_at in issue_times.values():
        date_counts[issued_at.date()] += 1
    issues = []
    for key, issued_at in sorted(issue_times.items(), key=lambda item: item[1]):
        label = issued_at.strftime("%d %b %Y")
        if date_counts[issued_at.date()] > 1:
            label += issued_at.strftime(" %H:%M UTC")
        issues.append({
            "key": key, "label": label,
            "title": issued_at.strftime("%A %d %B %Y %H:%M UTC"),
        })

    scores = []
    for method in methods:
        cells = []
        for lead in leads:
            accuracy = _accuracy(by_method_lead[(method, lead)])
            cells.append({
                "lead": lead, "wape": accuracy["wape"],
                "scored": len(by_method_lead[(method, lead)]),
                "within_band": accuracy["within_band"],
                "band_weeks": accuracy["band_weeks"],
                "within_band_percent": accuracy["within_band_percent"],
            })
        scores.append({"method": method, "cells": cells})

    return {
        "methods": methods,
        "leads": leads,
        "scores": scores,
        "issues": issues,
        "targets": [targets[key] for key in sorted(targets)],
    }


def _covers_financial_year(targets: list) -> bool:
    for year in range(financial_year(targets[0]), financial_year(targets[-1]) + 1):
        if targets[0] <= financial_year_start(year) and targets[-1] >= financial_year_start(year + 1) - timedelta(weeks=1):
            return True
    return False


def _paired_wape_interval(scored_by_method: dict) -> dict | None:
    """Compare Combined with same-week-last-year on shared weeks using circular calendar blocks."""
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
        "candidate": None,
        "benchmark": None,
        "ci_low": None,
        "ci_high": None,
        "resamples": 0,
        "acceptance": None,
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
    result["candidate"] = _accuracy([(forecast, actual) for _, forecast, _, actual, _ in paired])
    result["benchmark"] = _accuracy([(forecast, actual) for _, _, forecast, actual, _ in paired])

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
    if len(paired) < MIN_PAIRED_WEEKS or not _covers_financial_year(paired_targets):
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
    # Blocks wrap from the last week to the first so every week is equally likely to be drawn.
    prefix = [(0, 0, 0)]
    for offset in range(2 * span_weeks):
        target = paired_targets[0] + timedelta(weeks=offset % span_weeks)
        values = by_target.get(target, (0, 0, 0))
        previous = prefix[-1]
        prefix.append(tuple(previous[index] + values[index] for index in range(3)))

    blocks_per_sample = math.ceil(span_weeks / BOOTSTRAP_BLOCK_WEEKS)
    rng = random.Random(42)
    differences = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        candidate_total = benchmark_total = sampled_actual = 0
        for _ in range(blocks_per_sample):
            start = rng.randrange(span_weeks)
            end = start + BOOTSTRAP_BLOCK_WEEKS
            candidate_total += prefix[end][0] - prefix[start][0]
            benchmark_total += prefix[end][1] - prefix[start][1]
            sampled_actual += prefix[end][2] - prefix[start][2]
        if sampled_actual:
            differences.append(100 * (candidate_total - benchmark_total) / sampled_actual)

    if not differences:
        result["reason"] = "Bootstrap resamples contained no usable actual volume."
        return result
    result.update(
        ci_low=quantile(differences, 0.025),
        ci_high=quantile(differences, 0.975),
        resamples=len(differences),
    )
    first, second = result["candidate"], result["benchmark"]
    checks = {
        "wape": result["ci_high"] < 0,
        "bias": abs(first["bias"]) <= abs(second["bias"]),
        "within_band": (
            first["within_band_percent"] is not None
            and first["within_band_percent"] >= MIN_WITHIN_BAND_PERCENT
            and first["within_band"] >= second["within_band"]
        ),
    }
    result["acceptance"] = {**checks, "passed": all(checks.values())}
    return result


def _actual_weeks(actual_extract: ForecastDataExtract) -> tuple[dict, set]:
    rows = ForecastDataRecord.query.filter_by(
        extract_id=actual_extract.id,
    ).with_entities(ForecastDataRecord.data).yield_per(500)
    history = explore_intake_history(
        (data for (data,) in rows),
        actual_extract.captured_at.date(),
        period=actual_extract.order_period,
    )
    weeks, filled = zero_shutdown_weeks(list(history.weeks), tuple(snapshot_events()))
    return {week.start: week for week in weeks}, set(filled)


def _new_counts() -> dict:
    return {"recorded": 0, "scored": 0, "pending": 0, "excluded": 0}


def build_forecast_monitoring(actual_extract: ForecastDataExtract) -> dict:
    """Score only completed, observed or recorded-shutdown, unflagged actual weeks from one extract.

    Manual entries keep the latest issue per method and target week. Cohort entries are scored
    per issue lead, so a target forecast 7, 28 and 77 days ahead is never pooled into one score.
    """
    entries = ForecastIssuedPrediction.query.order_by(
        ForecastIssuedPrediction.issued_at.desc(),
        ForecastIssuedPrediction.id.desc(),
    ).all()
    latest = {}
    for entry in entries:
        issued_at = entry.issued_at
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=timezone.utc)
        if issued_at.date() > entry.target_week_start:
            continue
        issue_lead_days = (entry.target_week_start - issued_at.date()).days
        key = (entry.cohort, entry.method, entry.target_week_start, issue_lead_days if entry.cohort else None)
        latest.setdefault(key, (entry, issue_lead_days))

    fields_available = REQUIRED_FIELDS.issubset(actual_extract.source_settings.get("fields", ()))
    actual_weeks, shutdown_zero = _actual_weeks(actual_extract) if fields_available else ({}, set())

    details = []
    manual_pairs = defaultdict(list)
    manual_counts = defaultdict(_new_counts)
    cohort_pairs = defaultdict(list)
    cohort_counts = defaultdict(_new_counts)
    cohort_primary = defaultdict(lambda: defaultdict(dict))
    for (cohort, method, target, _), (entry, issue_lead_days) in sorted(
        latest.items(), key=lambda item: (item[0][2], item[0][0] or "", item[0][1], item[1][1]),
    ):
        group = (cohort, method, issue_lead_days) if cohort else method
        counts = (cohort_counts if cohort else manual_counts)[group]
        counts["recorded"] += 1
        week = actual_weeks.get(target)
        actual = None
        error = None
        if not fields_available:
            state = "excluded"
            status = "Required GBP fields missing from actual extract"
            counts["excluded"] += 1
        elif week is None:
            state = "pending"
            status = "No actual week in selected extract"
            counts["pending"] += 1
        elif week.partial:
            state = "pending"
            status = "Target week is incomplete at extract capture"
            counts["pending"] += 1
        elif week.exceptions:
            state = "excluded"
            status = "Quality-flagged week; excluded from scores"
            counts["excluded"] += 1
        elif week.net_gbp is None:
            state = "excluded"
            status = "No usable actual value (not zero)"
            counts["excluded"] += 1
        else:
            state = "scored"
            actual = week.net_gbp
            error = entry.forecast_gbp - actual
            status = (
                "Scored: recorded shutdown with no releases (zero actual)"
                if target.isoformat() in shutdown_zero else "Scored"
            )
            counts["scored"] += 1
            (cohort_pairs if cohort else manual_pairs)[group].append((entry.forecast_gbp, actual))
            if cohort and issue_lead_days == PRIMARY_LEAD_DAYS:
                cohort_primary[cohort][method][target] = (entry.forecast_gbp, actual, issue_lead_days)
        details.append({
            "cohort": cohort,
            "method": method,
            "target_week_start": target,
            "forecast_gbp": entry.forecast_gbp,
            "actual_gbp": actual,
            "error_gbp": error,
            "status": status,
            "state": state,
            "issued_at": entry.issued_at,
            "issue_lead_days": issue_lead_days,
            "extract_hash": entry.extract_hash,
            "source_extract_id": entry.extract_id,
            "experiment_id": entry.experiment_id,
        })

    summaries = [
        {"method": method, **counts, **_accuracy(manual_pairs[method])}
        for method, counts in sorted(manual_counts.items())
    ]
    cohort_rows = defaultdict(list)
    for (cohort, method, lead_days), counts in sorted(cohort_counts.items()):
        cohort_rows[cohort].append({
            "method": method, "issue_lead_days": lead_days,
            "primary": cohort == COHORT_NAME and lead_days == PRIMARY_LEAD_DAYS,
            **counts, **_accuracy(cohort_pairs[(cohort, method, lead_days)]),
        })
    cohorts = [
        {
            "name": cohort,
            "rows": rows,
            "paired_comparison": _paired_wape_interval(cohort_primary.get(cohort, {}))
            if {"Combined", "same-week-last-year"} <= {row["method"] for row in rows} else None,
        }
        for cohort, rows in sorted(cohort_rows.items())
    ]
    return {
        "entries": details,
        "summaries": summaries,
        "cohorts": cohorts,
        "waterfall": _weekly_waterfall(details),
        "fields_available": fields_available,
    }


def monitoring_focus(monitoring: dict, group: str | None, lead: str | None) -> dict:
    """Select one group and lead without pooling independently issued forecasts."""
    groups = [cohort["name"] for cohort in monitoring["cohorts"]]
    if monitoring["summaries"]:
        groups.append("")
    if group is None:
        group = "Weekly forecast" if "Weekly forecast" in groups else (groups[0] if groups else "")
    elif group not in groups:
        raise ValueError("Choose an available forecast group.")
    cohort = next((item for item in monitoring["cohorts"] if item["name"] == group), None)
    leads = sorted({row["issue_lead_days"] for row in cohort["rows"]}) if cohort else []
    selected_lead = None
    if leads:
        if lead is None:
            default_lead = 0 if group == WEEKLY_COHORT else PRIMARY_LEAD_DAYS
            selected_lead = default_lead if default_lead in leads else leads[0]
        else:
            try:
                selected_lead = int(lead)
            except ValueError:
                raise ValueError("Choose an available lead time.") from None
            if selected_lead not in leads:
                raise ValueError("Choose an available lead time.")
    entries = [
        entry for entry in monitoring["entries"]
        if (entry["cohort"] or "") == group
        and (selected_lead is None or entry["issue_lead_days"] == selected_lead)
    ]
    return {
        "groups": groups, "group": group, "leads": leads, "lead": selected_lead,
        "cohort": cohort, "entries": entries,
        "primary": group == COHORT_NAME and selected_lead == PRIMARY_LEAD_DAYS,
        "counts": {state: sum(entry["state"] == state for entry in entries)
                   for state in ("scored", "pending", "excluded")},
        "chart": [
            {"week": entry["target_week_start"].isoformat(), "method": entry["method"],
             "forecast": entry["forecast_gbp"], "actual": entry["actual_gbp"],
             "error": entry["error_gbp"]}
            for entry in entries
        ],
    }
