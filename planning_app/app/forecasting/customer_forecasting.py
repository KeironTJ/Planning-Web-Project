"""Reconciled recorded customer contributions for prior-only experiments."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from .tuning_config import RollingSettings
from .weekly_intake import IntakeWeek, explore_intake_history


@dataclass
class CustomerSeries:
    customers: list[str]
    weeks: dict[str, list[IntakeWeek]]
    ranking: dict


@dataclass
class GroupSeries:
    groups: list[str]
    weeks: dict[str, list[IntakeWeek]]
    ranking: dict


SCOPE_SOURCES = {
    "customers": ("Customer", "customer_id"),
    "customer_group": ("Epicor customer group", "customer_group"),
}


def _same_observation(original: IntakeWeek | None, week: IntakeWeek) -> bool:
    """Captured and supplied weeks agree; a no-release week may be supplied as a recorded shutdown zero."""
    if original is None or (original.exceptions, original.partial) != (week.exceptions, week.partial):
        return False
    if original.net_gbp is None and not original.releases and week.net_gbp == 0:
        return True
    return original.net_gbp == week.net_gbp


def scope_choices(rows: list[dict], field: str) -> list[str]:
    return sorted({
        value.strip() for row in rows
        if isinstance(value := row.get(field), str) and value.strip()
    })


def build_scoped_weeks(
    rows: list[dict], company_weeks: list[IntakeWeek], captured_on: date,
    scope: str, keys: tuple[str, ...], period: tuple[date, date] | None = None,
) -> tuple[list[IntakeWeek], dict]:
    """Weekly recorded net GBP for selected customers/groups, using each release's captured label."""
    axis, field = SCOPE_SOURCES[scope]
    unknown = sorted(set(keys) - set(scope_choices(rows, field)))
    if unknown:
        raise ValueError(f"Not present in this saved extract: {', '.join(unknown[:5])}.")
    profile = explore_intake_history(rows, captured_on, period=period, mix_axes=(axis,))
    captured = {week.start: week for week in profile.weeks}
    selected = set(keys)
    weeks, selected_total, company_total = [], Decimal(0), Decimal(0)
    for week in company_weeks:
        original = captured.get(week.start)
        if not _same_observation(original, week):
            raise ValueError(f"Scoped observations do not match company history for {week.start}.")
        if week.net_gbp is None:
            weeks.append(replace(week, net_gbp=None))
            continue
        value = sum((
            item.gbp for (status, identity), item in profile.mix_by_start[axis].get(week.start, {}).items()
            if status == "assigned" and identity[0] in selected
        ), Decimal(0))
        weeks.append(replace(week, net_gbp=value))
        if not week.exceptions:
            selected_total += value
            company_total += week.net_gbp
    if selected_total == 0:
        raise ValueError("The selection has no recorded net GBP in usable weeks. Choose other customers or groups.")
    return weeks, {
        "scope": scope, "keys": list(keys),
        "selected_net_gbp": str(selected_total), "company_net_gbp": str(company_total),
        "share_of_company": str(100 * selected_total / company_total) if company_total > 0 else None,
    }


def build_customer_series(
    rows: list[dict], company_weeks: list[IntakeWeek], captured_on: date,
    config: RollingSettings, period: tuple[date, date] | None = None,
) -> CustomerSeries:
    keys, weeks, ranking = _build_contribution_series(
        rows, company_weeks, captured_on, config, "customers", config.customer_limit, period,
    )
    ranking["customers"] = [
        {"customer_id": entry["key"], "net_gbp": entry["net_gbp"]} for entry in ranking["selected"]
    ]
    ranking["top_five_share"] = ranking["selected_share"]
    return CustomerSeries(keys, weeks, ranking)


def build_group_series(
    rows: list[dict], company_weeks: list[IntakeWeek], captured_on: date,
    config: RollingSettings, period: tuple[date, date] | None = None,
) -> GroupSeries:
    keys, weeks, ranking = _build_contribution_series(
        rows, company_weeks, captured_on, config, "customer_group", 0, period,
    )
    return GroupSeries(keys, weeks, ranking)


def _build_contribution_series(
    rows: list[dict], company_weeks: list[IntakeWeek], captured_on: date,
    config: RollingSettings, scope: str, limit: int, period: tuple[date, date] | None,
) -> tuple[list[str], dict[str, list[IntakeWeek]], dict]:
    axis, _ = SCOPE_SOURCES[scope]
    prefix = "customer" if scope == "customers" else "group"
    profile = explore_intake_history(rows, captured_on, period=period, mix_axes=(axis,))
    captured = {week.start: week for week in profile.weeks}
    for week in company_weeks:
        original = captured.get(week.start)
        if not _same_observation(original, week):
            raise ValueError(f"Customer/group observations do not match company history for {week.start}.")
    cutoff = config.tuning_start + timedelta(days=(-config.tuning_start.weekday()) % 7)
    earliest = config.training_start
    if config.window == "fixed":
        earliest = max(earliest, cutoff - timedelta(weeks=config.window_weeks))
    ranking_weeks = [
        week for week in company_weeks
        if earliest <= week.start < cutoff and not week.partial and not week.exceptions and week.net_gbp is not None
    ]
    totals: dict[str, Decimal] = defaultdict(Decimal)
    unknown = Decimal(0)
    for week in ranking_weeks:
        for (status, identity), value in profile.mix_by_start[axis].get(week.start, {}).items():
            if status == "assigned":
                totals[identity[0]] += value.gbp
            else:
                unknown += value.gbp
    keys = sorted(totals, key=lambda key: (-totals[key], key))
    if limit:
        keys = [key for key in keys if totals[key] > 0][:limit]
    if not keys or (limit and len(keys) != limit):
        raise ValueError(
            ("Customer forecasting needs at least five customers" if limit == 5 else
             f"{axis} forecasting needs {'at least ' + str(limit) if limit else 'observed'} identities")
            + " with recorded history before the first tuning origin. Move tuning later, "
            "reduce the customer limit or leave this comparison off."
        )
    series: dict[str, list[IntakeWeek]] = {f"{prefix}:{key}": [] for key in keys}
    series["remainder"] = []
    for week in company_weeks:
        values = {key: Decimal(0) for key in keys}
        for (status, identity), value in profile.mix_by_start[axis].get(week.start, {}).items():
            if status == "assigned" and identity[0] in values:
                values[identity[0]] += value.gbp
        for key in keys:
            series[f"{prefix}:{key}"].append(replace(
                week, net_gbp=values[key] if week.net_gbp is not None else None,
            ))
        series["remainder"].append(replace(
            week, net_gbp=week.net_gbp - sum(values.values()) if week.net_gbp is not None else None,
        ))
    company_total = sum((week.net_gbp for week in ranking_weeks), Decimal(0))
    selected_total = sum((totals[key] for key in keys), Decimal(0))
    return keys, series, {
        "cutoff": cutoff.isoformat(), "earliest": earliest.isoformat(),
        "weeks": len(ranking_weeks), "scope": scope, "limit": limit,
        "selected": [{"key": key, "net_gbp": str(totals[key])} for key in keys],
        "selected_share": str(100 * selected_total / company_total) if company_total > 0 else None,
        "unattributed_net_gbp": str(unknown),
    }
