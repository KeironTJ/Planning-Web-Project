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


def build_customer_series(
    rows: list[dict], company_weeks: list[IntakeWeek], captured_on: date,
    config: RollingSettings, period: tuple[date, date] | None = None,
) -> CustomerSeries:
    profile = explore_intake_history(rows, captured_on, period=period, mix_axes=("Customer",))
    captured = {week.start: week for week in profile.weeks}
    for week in company_weeks:
        original = captured.get(week.start)
        if original is None or (
            original.net_gbp, original.exceptions, original.partial
        ) != (week.net_gbp, week.exceptions, week.partial):
            raise ValueError(f"Customer observations do not match company history for {week.start}.")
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
        for (status, identity), value in profile.mix_by_start["Customer"].get(week.start, {}).items():
            if status == "assigned":
                totals[identity[0]] += value.gbp
            else:
                unknown += value.gbp
    customers = sorted((key for key, value in totals.items() if value > 0), key=lambda key: (-totals[key], key))[:5]
    if len(customers) != 5:
        raise ValueError(
            "Customer forecasting needs at least five customers with positive recorded net GBP before "
            "the first tuning origin. Move tuning later or leave customer forecasting off."
        )
    series: dict[str, list[IntakeWeek]] = {f"customer:{key}": [] for key in customers}
    series["remainder"] = []
    for week in company_weeks:
        values = {key: Decimal(0) for key in customers}
        for (status, identity), value in profile.mix_by_start["Customer"].get(week.start, {}).items():
            if status == "assigned" and identity[0] in values:
                values[identity[0]] += value.gbp
        for key in customers:
            series[f"customer:{key}"].append(replace(
                week, net_gbp=values[key] if week.net_gbp is not None else None,
            ))
        series["remainder"].append(replace(
            week, net_gbp=week.net_gbp - sum(values.values()) if week.net_gbp is not None else None,
        ))
    company_total = sum((week.net_gbp for week in ranking_weeks), Decimal(0))
    top_total = sum((totals[key] for key in customers), Decimal(0))
    return CustomerSeries(
        customers, series, {
            "cutoff": cutoff.isoformat(), "earliest": earliest.isoformat(),
            "weeks": len(ranking_weeks),
            "customers": [{"customer_id": key, "net_gbp": str(totals[key])} for key in customers],
            "top_five_share": str(100 * top_total / company_total) if company_total > 0 else None,
            "unattributed_net_gbp": str(unknown),
        },
    )
