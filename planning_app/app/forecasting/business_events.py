"""Validated, versioned business-event configuration."""

from datetime import date, datetime, timezone

from sqlalchemy import update

from app.core.exceptions import ValidationError
from app.extensions import db
from app.planning.workorder_plan.models import CustomerGroup
from app.sales.orders.models import SalesOrder

from .models import ForecastBusinessEvent


SCOPES = {
    "all": "Company-wide",
    "customer": "Customer",
    "planning_group": "Planning customer group",
    "epicor_group": "Epicor customer group",
}
EVENT_TYPES = {"shutdown": "Shutdown", "promotion": "Promotion"}


def event_scope_options() -> dict[str, dict[str, str]]:
    planning = {str(group.id): group.name for group in CustomerGroup.query.order_by(CustomerGroup.name)}
    customers: dict[str, set[str]] = {}
    for customer_id, name in db.session.query(SalesOrder.customer_id, SalesOrder.customer_name).distinct():
        if customer_id and customer_id.strip():
            customers.setdefault(customer_id.strip(), set())
            if name and name.strip():
                customers[customer_id.strip()].add(name.strip())
    customer_labels = {
        key: f"{key} — {next(iter(names))}" if len(names) == 1
        else f"{key} — {'Conflicting names' if names else 'Name unavailable'}"
        for key, names in sorted(customers.items())
    }
    epicor = {
        group.strip(): group.strip()
        for (group,) in db.session.query(SalesOrder.customer_group).distinct()
        if group and group.strip()
    }
    return {"customer": customer_labels, "planning_group": planning, "epicor_group": epicor}


def save_event(values, user_id: int, *, previous: ForecastBusinessEvent | None = None) -> ForecastBusinessEvent:
    name = values.get("name", "").strip()
    event_type = values.get("event_type", "")
    scope = values.get("scope", "")
    if not name or len(name) > 120:
        raise ValidationError("Enter an event name of at most 120 characters.")
    if event_type not in EVENT_TYPES or scope not in SCOPES:
        raise ValidationError("Choose a valid event type and scope.")
    try:
        start = date.fromisoformat(values.get("start_date", ""))
        end = date.fromisoformat(values.get("end_date", ""))
        raw_known = values.get("known_from", "").strip()
        known = date.fromisoformat(raw_known) if raw_known else None
    except ValueError as exc:
        raise ValidationError("Enter valid event dates in YYYY-MM-DD format.") from exc
    if start > end:
        raise ValidationError("The start date must not be after the end date.")
    if known and known > datetime.now(timezone.utc).date():
        raise ValidationError("The known-from date cannot be in the future.")
    key = values.get(f"{scope}_key", "").strip() if scope != "all" else None
    options = event_scope_options()
    if scope != "all" and key not in options[scope]:
        raise ValidationError("Choose an existing customer or customer group for this scope.")
    now = datetime.now(timezone.utc)
    if previous is not None:
        _retire(previous, user_id, now)
    event = ForecastBusinessEvent(
        name=name, event_type=event_type, start_date=start, end_date=end,
        scope=scope, scope_key=key, scope_label=options[scope][key] if key else None,
        known_from=known, created_at=now, created_by_id=user_id,
        supersedes_id=previous.id if previous else None,
    )
    db.session.add(event)
    db.session.commit()
    return event


def retire_event(event: ForecastBusinessEvent, user_id: int) -> None:
    _retire(event, user_id, datetime.now(timezone.utc))
    db.session.commit()


def _retire(event: ForecastBusinessEvent, user_id: int, now: datetime) -> None:
    updated = db.session.execute(
        update(ForecastBusinessEvent)
        .where(ForecastBusinessEvent.id == event.id, ForecastBusinessEvent.retired_at.is_(None))
        .values(retired_at=now, retired_by_id=user_id)
    ).rowcount
    if updated != 1:
        raise ValidationError("This event has already been replaced or retired. Refresh the calendar.")


def snapshot_events() -> list[dict]:
    events = ForecastBusinessEvent.query.filter_by(retired_at=None).order_by(ForecastBusinessEvent.id).all()
    return [{
        "id": event.id, "name": event.name, "event_type": event.event_type,
        "start": event.start_date.isoformat(), "end": event.end_date.isoformat(),
        "scope": event.scope, "scope_key": event.scope_key, "scope_label": event.scope_label,
        "known_from": event.known_from.isoformat() if event.known_from else None,
        "created_at": event.created_at.isoformat(),
    } for event in events]
