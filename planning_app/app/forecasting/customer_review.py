"""Descriptive customer-change and shutdown-coverage review of a saved capture."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from .weekly_intake import (
    _order_date, explore_intake_history, financial_year,
)


def customer_choices(rows: list[dict]) -> dict[str, str]:
    names: dict[str, set[str]] = {}
    for row in rows:
        identity = row.get("customer_id")
        if isinstance(identity, str) and identity.strip():
            identity = identity.strip()
            names.setdefault(identity, set())
            name = row.get("customer_name")
            if isinstance(name, str) and name.strip():
                names[identity].add(name.strip())
    return {
        key: f"{key} - {next(iter(labels)) if len(labels) == 1 else 'Conflicting names' if labels else 'Name unavailable'}"
        for key, labels in sorted(names.items())
    }


def review_customer_changes(
    rows: list[dict], captured_on: date, period: tuple[date, date] | None, *,
    customer_a: set[str], customer_b: set[str], change: date, exit_date: date,
    start: date, end: date, run_result: dict | None = None,
) -> dict:
    if not customer_a or not customer_b or customer_a & customer_b:
        raise ValueError("Choose two nonempty, non-overlapping customer sets.")
    if not (customer_a | customer_b).issubset(customer_choices(rows)):
        raise ValueError("Choose customer IDs present in this saved extract.")
    if not start < change < exit_date <= end or end >= captured_on:
        raise ValueError("Dates must follow: review start < change < exit <= review end < capture date.")
    history = explore_intake_history(rows, captured_on, period=period, mix_axes=("Customer",))
    if not history.weeks or start < history.weeks[0].start or end > history.weeks[-1].end:
        raise ValueError("Choose a review period covered by this extract.")
    records_by_week = Counter()
    for row in rows:
        day = _order_date(row.get("order_date"))
        if day is not None:
            records_by_week[day - timedelta(days=day.weekday())] += 1
    weekly = []
    for week in history.weeks:
        values = dict.fromkeys(("a", "b", "other", "unattributed"), Decimal(0))
        for (status, identity), value in history.mix_by_start["Customer"].get(week.start, {}).items():
            key = (
                "unattributed" if status != "assigned"
                else "a" if identity[0] in customer_a
                else "b" if identity[0] in customer_b else "other"
            )
            values[key] += value.gbp
        if week.net_gbp is None:
            values = dict.fromkeys(values, None)
        elif sum(values.values()) != week.net_gbp:
            raise ValueError(f"Customer contributions do not reconcile for {week.start}.")
        boundary = week.start < change <= week.end or week.start < exit_date <= week.end
        segment = "Before change" if week.end < change else "Between changes" if week.end < exit_date else "After exit"
        eligible = (
            not week.partial and not week.exceptions and week.net_gbp is not None and not boundary
            and week.start >= start and week.end <= end
        )
        weekly.append({
            "week": week, **values, "company": week.net_gbp, "boundary": boundary,
            "eligible": eligible, "segment": segment, "source_rows": records_by_week[week.start],
            "year": financial_year(week.start),
        })
    selected = [item for item in weekly if item["week"].start <= end and item["week"].end >= start]
    segments = []
    for label in ("Before change", "Between changes", "After exit"):
        sample = [item for item in selected if item["eligible"] and item["segment"] == label]
        averages = {
            key: sum((item[key] for item in sample), Decimal(0)) / len(sample) if sample else None
            for key in ("a", "b", "other", "unattributed", "company")
        }
        segments.append({"label": label, "weeks": len(sample), "averages": averages})
    baseline = segments[0]["averages"]
    for segment in segments:
        segment["changes"] = {
            key: 100 * (value - baseline[key]) / baseline[key]
            if value is not None and baseline[key] is not None and baseline[key] > 0 else None
            for key, value in segment["averages"].items()
        }
    return {
        "weekly": selected, "segments": segments,
        "gaps": shutdown_coverage(weekly, run_result) if run_result else [],
    }


def shutdown_coverage(weekly: list[dict], result: dict) -> list[dict]:
    """Use the run's immutable event snapshot and saved scoring exclusions."""
    settings = result["settings"]
    lower, upper = date.fromisoformat(settings["evaluation_start"]), date.fromisoformat(settings["evaluation_end"])
    scored = {row["target"] for row in result["predictions"]}
    gap_rows = []
    for item in weekly:
        week = item["week"]
        if not lower <= week.start <= upper:
            continue
        overlaps = [
            event for event in result["events"] if event["event_type"] == "shutdown"
            and date.fromisoformat(event["start"]) <= week.end and date.fromisoformat(event["end"]) >= week.start
        ]
        if not overlaps:
            continue
        reasons = []
        for exclusion in result["excluded"]:
            origin = date.fromisoformat(exclusion["origin"])
            if exclusion.get("target") == week.start.isoformat() or (
                "target" not in exclusion and origin <= week.start < origin + timedelta(weeks=settings["horizon"])
            ):
                reasons.append(f"Origin {origin}: {exclusion['reason']}")
        is_scored = week.start.isoformat() in scored
        if not is_scored and not reasons:
            reasons.append("Not in saved scored pairs; inspect the run's configured cadence and exclusions.")
        gap_rows.append({**item, "events": overlaps, "scored": is_scored, "reasons": list(dict.fromkeys(reasons))})
    return gap_rows
