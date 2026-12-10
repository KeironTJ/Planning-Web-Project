"""Saved local VA05 observations and non-correcting quality checks."""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from itertools import groupby

from flask import current_app
from sqlalchemy import Integer, cast, delete, exists, func, insert, select, update
from sqlalchemy.dialects.postgresql import JSONB

from app.auth.models import AuditLog
from app.core.exceptions import NotFoundError, ValidationError
from app.extensions import db
from app.sales.orders.models import SalesOrder

from .models import (
    ForecastDataDecision,
    ForecastDataExtract,
    ForecastDataNote,
    ForecastDataRecord,
    ForecastFeatureDecision,
    ForecastIssuedPrediction,
)
from .weekly_intake import main_release_value, release_order_date


RULES_VERSION = "va05-local-v6"
MAX_PAGE_REVIEWS = 100
RETIRED_REVIEW_RULES = frozenset({"missing_received", "conflicting_received", "missing_uom"})
RULES = {
    "missing_main": "Release has no main/no-assembly row",
    "conflicting_qty": (
        "Main rows have conflicting non-null release quantities"
    ),
    "conflicting_value": (
        "Main rows have conflicting non-null GBP release values"
    ),
    "missing_ship_by": "Missing required ship-by date",
    "ship_by_before_order": "Required ship-by date precedes order date",
    "missing_qty": "Missing main-row release quantity",
    "nonpositive_qty": "Nonpositive main-row release quantity",
    "missing_value": "Missing main-row GBP release value",
    "nonpositive_value": "Nonpositive main-row GBP release value",
}
DECISION_STATUSES = {
    "investigate": "Needs investigation",
    "accepted": "Accepted with evidence",
    "source_correction": "Source correction required",
}
NONPOSITIVE_GBP_GROUPS = {
    "void_zero": "Zero GBP, consistently void",
    "nonvoid_zero": "Zero GBP, consistently not void",
    "uncertain": "Conflicting or incomplete main observations",
    "negative": "Negative GBP",
}


def group_nonpositive_gbp(
    rows: Iterable[tuple[int, dict, list[str]]],
) -> dict[str, list[int]]:
    """Group flagged row IDs using every main observation for their release."""
    observations: dict[tuple[int, ...], list[tuple[object, object]]] = defaultdict(list)
    flagged: list[tuple[int, tuple[int, ...] | None]] = []
    for record_id, data, findings in rows:
        if data.get("assembly_seq") not in (0, None):
            continue
        key = tuple(data.get(field) for field in ("order_num", "order_line", "rel_num"))
        complete_key = key if None not in key else None
        if complete_key is not None:
            observations[complete_key].append((data.get("release_price_gbp"), data.get("void_line")))
        if "nonpositive_value" in findings:
            flagged.append((record_id, complete_key))

    groups: dict[str, list[int]] = {key: [] for key in NONPOSITIVE_GBP_GROUPS}
    for record_id, key in flagged:
        amount, voided = main_release_value(observations[key]) if key is not None else (None, None)
        if amount is None or voided is None or amount > 0:
            group = "uncertain"
        elif amount < 0:
            group = "negative"
        else:
            group = "void_zero" if voided else "nonvoid_zero"
        groups[group].append(record_id)
    return groups
SNAPSHOT_FIELDS = (
    "id",
    "order_num",
    "order_line",
    "rel_num",
    "assembly_seq",
    "job_num",
    "model",
    "size_desc",
    "prod_size",
    "customer_id",
    "customer_group",
    "order_date",
    "order_received_date",
    "req_date",
    "release_qty",
    "release_price",
    "release_price_gbp",
    "ium",
    "currency_code",
    "exchange_rate",
    "void_line",
    "imported_at",
)
CAPTURE_FIELDS = (*SNAPSHOT_FIELDS, "customer_name")


def json_array_elements(array):
    """Expose a JSON array as rows on supported databases."""
    dialect = db.session.get_bind().dialect.name
    if dialect == "sqlite":
        elements = func.json_each(array).table_valued("value")
    elif dialect == "postgresql":
        elements = func.jsonb_array_elements_text(
            cast(array, JSONB)
        ).table_valued("value").render_derived()
    else:
        raise RuntimeError(f"Finding filter is unsupported on {dialect}.")
    return elements


def finding_elements():
    return json_array_elements(ForecastDataRecord.findings)


def matching_record_ids(record_ids: list[int]):
    ids = json_array_elements(json.dumps(record_ids))
    return ForecastDataRecord.id.in_(select(cast(ids.c.value, Integer)))


def finding_matches(finding: str):
    """Match an exact saved JSON-array element on supported databases."""
    elements = finding_elements()
    return exists(
        select(1).select_from(elements).where(elements.c.value == finding)
    )


def review_findings(findings: Iterable[str]) -> list[str]:
    return [finding for finding in findings if finding not in RETIRED_REVIEW_RULES]


def has_review_findings():
    elements = finding_elements()
    return exists(select(1).select_from(elements).where(
        elements.c.value.notin_(sorted(RETIRED_REVIEW_RULES)),
    ))


def review_summary(extract: ForecastDataExtract) -> dict:
    """Project current review checks without rewriting a saved capture."""
    summary = extract.summary
    if not RETIRED_REVIEW_RULES.intersection(summary["rules"]):
        return summary
    return {
        **summary,
        "rules": {key: label for key, label in summary["rules"].items() if key not in RETIRED_REVIEW_RULES},
        "counts": {key: count for key, count in summary["counts"].items() if key not in RETIRED_REVIEW_RULES},
        "flagged_rows": ForecastDataRecord.query.filter(
            ForecastDataRecord.extract_id == extract.id, has_review_findings(),
        ).count(),
    }


def _serialize(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _release_findings(rows: list[dict]) -> list[str]:
    main_rows = [row for row in rows if row["assembly_seq"] in (None, 0)]
    findings = []
    if not main_rows:
        findings.append("missing_main")
    for field, rule in (
        ("release_qty", "conflicting_qty"),
        ("release_price_gbp", "conflicting_value"),
    ):
        if (
            len({row[field] for row in main_rows if row[field] is not None})
            > 1
        ):
            findings.append(rule)
    return findings


def _row_findings(row: dict) -> list[str]:
    findings = []
    if row["req_date"] is None:
        findings.append("missing_ship_by")
    elif row["order_date"] and row["req_date"] < row["order_date"]:
        findings.append("ship_by_before_order")
    if row["assembly_seq"] in (None, 0):
        for field, missing, nonpositive in (
            ("release_qty", "missing_qty", "nonpositive_qty"),
            ("release_price_gbp", "missing_value", "nonpositive_value"),
        ):
            if row[field] is None:
                findings.append(missing)
            elif row[field] <= 0:
                findings.append(nonpositive)
    return findings


def save_va05_extract(
    user_id: int, *, period: tuple[date, date] | None = None,
) -> ForecastDataExtract:
    """Capture parsed local values atomically, without running an import."""
    captured_at = datetime.now(timezone.utc)
    if period and not date(2, 1, 1) <= period[0] <= period[1] <= captured_at.date():
        raise ValidationError("Choose an ordered date range ending no later than today.")
    rules = RULES if period is None else {
        **RULES,
        "unassigned_order_date": "Release has no consistent order date; outside period totals",
        "invalid_weekly_gbp": "Main rows have missing or conflicting GBP for weekly intake",
        "invalid_weekly_void": "Main rows have missing or conflicting void status for weekly intake",
    }
    extract = ForecastDataExtract(
        captured_at=captured_at,
        captured_by_id=user_id,
        source="bskyVA05v1",
        rules_version=RULES_VERSION,
        row_count=0,
        content_hash="",
        source_settings={
            "capture_environment": current_app.config.get("APP_ENVIRONMENT"),
            "origin": "local_sales_orders",
            "selection": "All locally retained rows at capture",
            "baq_parameters": "Not retained by the operational importer",
            "original_intake": "Unverified: observed release values only",
            "fields": list(CAPTURE_FIELDS),
        },
        summary={},
    )
    if period:
        extract.source_settings.update(
            selection="Inclusive Epicor order-date period plus unassignable releases for review",
            order_date_from=period[0].isoformat(),
            order_date_to=period[1].isoformat(),
        )
    db.session.add(extract)
    db.session.flush()
    query = (
        db.session.query(
            *(getattr(SalesOrder, field) for field in CAPTURE_FIELDS)
        )
        .order_by(
            SalesOrder.order_num,
            SalesOrder.order_line,
            SalesOrder.rel_num,
            SalesOrder.id,
        )
        .yield_per(500)
    )
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "source": extract.source,
                "rules_version": extract.rules_version,
                "source_settings": extract.source_settings,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    counts = Counter()
    row_count = flagged_count = release_count = order_count = unassigned = 0
    pending = []
    for _, order_rows in groupby(query, key=lambda row: row.order_num):
        order_data = [dict(row._mapping) for row in order_rows]
        selected = []
        for _, release_rows in groupby(order_data, key=lambda row: (row["order_line"], row["rel_num"])):
            rows = list(release_rows)
            ordered = release_order_date([
                (row["order_date"], row["assembly_seq"] in (None, 0)) for row in rows
            ]) if period else None
            if period and ordered is not None and not period[0] <= ordered <= period[1]:
                continue
            selected.append((rows, ordered))
        if not selected:
            continue
        order_count += 1
        for rows, ordered in selected:
            release_count += 1
            common = _release_findings(rows)
            if period:
                if ordered is None:
                    unassigned += 1
                    common.append("unassigned_order_date")
                main = [row for row in rows if row["assembly_seq"] in (None, 0)]
                if main:
                    for field, rule in (
                        ("release_price_gbp", "invalid_weekly_gbp"),
                        ("void_line", "invalid_weekly_void"),
                    ):
                        values = {row[field] for row in main}
                        if None in values or len(values) != 1:
                            common.append(rule)
            for row in rows:
                findings = common + _row_findings(row)
                data = {
                    field: _serialize(row[field]) for field in CAPTURE_FIELDS
                }
                digest.update(b"\n")
                digest.update(
                    json.dumps(
                        data,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
                pending.append(
                    {
                        "extract_id": extract.id,
                        "source_row_id": row["id"],
                        "data": data,
                        "findings": findings,
                        "has_findings": bool(findings),
                    }
                )
                row_count += 1
                flagged_count += bool(findings)
                counts.update(findings)
                if len(pending) >= 500:
                    db.session.execute(insert(ForecastDataRecord), pending)
                    pending.clear()
    if not row_count:
        db.session.rollback()
        raise ValidationError(
            "No local VA05 rows match the requested period." if period
            else "No local VA05 rows to capture. Import sales orders first."
        )
    if pending:
        db.session.execute(insert(ForecastDataRecord), pending)
    extract.row_count = row_count
    extract.content_hash = digest.hexdigest()
    extract.summary = {
        "flagged_rows": flagged_count,
        "release_count": release_count,
        "order_count": order_count,
        "rules": rules,
        "counts": dict(counts),
    }
    if period:
        extract.summary["unassigned_releases"] = unassigned
    db.session.add(
        AuditLog(
            user_id=user_id,
            action="forecast_data_extract_saved",
            resource="forecast_data_extract",
            details=json.dumps(
                {
                    "extract_id": extract.id,
                    "row_count": row_count,
                    "content_hash": extract.content_hash,
                    "rules_version": extract.rules_version,
                }
            ),
        )
    )
    db.session.commit()
    return extract


def _lock_extract(
    extract_id: int, capture_identity: str | None,
) -> ForecastDataExtract:
    # Serialize deletion with evidence writes, including on SQLite where
    # SELECT FOR UPDATE is unavailable and foreign keys may not be enabled.
    result = db.session.connection().execute(
        update(ForecastDataExtract.__table__)
        .where(ForecastDataExtract.id == extract_id)
        .values(row_count=ForecastDataExtract.row_count)
    )
    extract = (
        db.session.get(ForecastDataExtract, extract_id, populate_existing=True)
        if result.rowcount == 1 else None
    )
    if extract is None:
        db.session.rollback()
        raise NotFoundError("The saved VA05 extract does not exist.")
    if (
        capture_identity is not None
        and extract.capture_identity != capture_identity
    ):
        db.session.rollback()
        raise ValidationError(
            "The extract has changed. Reopen it before continuing."
        )
    return extract


def extract_has_reviews(extract_id: int) -> bool:
    return bool(db.session.scalar(select(exists(
        select(ForecastDataDecision.id)
        .join(
            ForecastDataRecord,
            ForecastDataRecord.id == ForecastDataDecision.record_id,
        )
        .where(ForecastDataRecord.extract_id == extract_id)
    ))))


def save_extract_note(
    extract_id: int, body: str, user_id: int, capture_identity: str,
) -> None:
    body = body.strip()
    if not body or len(body) > 2000:
        raise ValidationError("Enter a note between 1 and 2,000 characters.")
    _lock_extract(extract_id, capture_identity)
    note = ForecastDataNote(
        extract_id=extract_id, body=body, author_id=user_id,
    )
    db.session.add(note)
    db.session.flush()
    db.session.add(AuditLog(
        user_id=user_id,
        action="forecast_data_note_added",
        resource="forecast_data_extract",
        details=json.dumps({"extract_id": extract_id, "note_id": note.id}),
    ))
    db.session.commit()


FEATURE_DECISIONS = {"test": "Test", "defer": "Defer", "reject": "Reject"}
FEATURE_AVAILABILITY = {
    "known": "Known at cutoff", "unknown": "Not yet established", "unavailable": "Not available at cutoff",
}


def save_feature_decision(
    extract_id: int, user_id: int, capture_identity: str, expected_id: int | None,
    *, feature: str, decision: str, availability: str, coverage: str, evidence: str,
    cutoff_details: str, rationale: str,
) -> None:
    """Append an assessment only if the displayed revision is still current."""
    feature = feature.strip()
    fields = {
        "Coverage": coverage.strip(), "Evidence": evidence.strip(),
        "Cutoff details": cutoff_details.strip(), "Rationale": rationale.strip(),
    }
    if not feature or len(feature) > 120:
        raise ValidationError("Enter a feature name between 1 and 120 characters.")
    if decision not in FEATURE_DECISIONS or availability not in FEATURE_AVAILABILITY:
        raise ValidationError("Choose a valid decision and cutoff availability.")
    for label, value in fields.items():
        if not value or len(value) > 2000:
            raise ValidationError(f"{label} must be between 1 and 2,000 characters.")
    if expected_id is None or expected_id < 0:
        raise ValidationError("Reopen the feature decisions page before saving.")
    _lock_extract(extract_id, capture_identity)
    key = feature.casefold()
    latest = db.session.scalar(
        select(ForecastFeatureDecision.id).where(
            ForecastFeatureDecision.extract_id == extract_id,
            ForecastFeatureDecision.feature_key == key,
        ).order_by(ForecastFeatureDecision.id.desc()).limit(1)
    )
    if (latest or 0) != expected_id:
        db.session.rollback()
        raise ValidationError("This feature has changed or already exists. Review its latest decision before saving.")
    entry = ForecastFeatureDecision(
        extract_id=extract_id, feature=feature, feature_key=key,
        decision=decision, availability=availability, coverage=fields["Coverage"],
        evidence=fields["Evidence"], cutoff_details=fields["Cutoff details"],
        rationale=fields["Rationale"], author_id=user_id,
    )
    db.session.add(entry)
    db.session.flush()
    db.session.add(AuditLog(
        user_id=user_id, action="forecast_feature_decision_saved",
        resource="forecast_data_extract",
        details=json.dumps({"extract_id": extract_id, "feature_decision_id": entry.id}),
    ))
    db.session.commit()


def delete_unreviewed_extract(
    extract_id: int, user_id: int, capture_identity: str,
) -> None:
    extract = _lock_extract(extract_id, capture_identity)
    from .models import ForecastReleaseAdjustment, ForecastRowExclusion
    if (db.session.scalar(select(exists().where(ForecastReleaseAdjustment.extract_id == extract_id)))
            or db.session.scalar(select(exists().where(ForecastRowExclusion.extract_id == extract_id)))):
        db.session.rollback()
        raise ValidationError("Extracts with adjustment evidence cannot be deleted.")
    if db.session.scalar(select(exists().where(ForecastDataExtract.derived_from_id == extract_id))):
        db.session.rollback()
        raise ValidationError("Extracts used by adjusted extracts cannot be deleted.")
    has_notes = db.session.scalar(select(exists().where(
        ForecastDataNote.extract_id == extract_id,
    )))
    from .models import ForecastExperiment
    has_experiments = db.session.scalar(select(exists().where(
        ForecastExperiment.extract_id == extract_id,
    )))
    if has_experiments:
        db.session.rollback()
        raise ValidationError("Extracts with model experiments cannot be deleted.")
    has_issued_forecasts = db.session.scalar(select(exists().where(
        ForecastIssuedPrediction.extract_id == extract_id,
    )))
    if has_issued_forecasts:
        db.session.rollback()
        raise ValidationError("Extracts with issued forecast records cannot be deleted.")
    if db.session.scalar(select(exists().where(ForecastFeatureDecision.extract_id == extract_id))):
        db.session.rollback()
        raise ValidationError("Extracts with feature decisions cannot be deleted.")
    if has_notes or extract_has_reviews(extract_id):
        db.session.rollback()
        raise ValidationError(
            "Extracts with notes or row reviews cannot be deleted."
        )
    db.session.add(AuditLog(
        user_id=user_id,
        action="forecast_data_extract_deleted",
        resource="forecast_data_extract",
        details=json.dumps({
            "extract_id": extract.id,
            "captured_at": extract.captured_at.isoformat(),
            "row_count": extract.row_count,
            "content_hash": extract.content_hash,
        }),
    ))
    db.session.execute(delete(ForecastDataRecord).where(
        ForecastDataRecord.extract_id == extract.id,
    ))
    db.session.delete(extract)
    db.session.commit()


def _review_rationale(status: str, rationale: str) -> str:
    if status not in DECISION_STATUSES:
        raise ValidationError("Choose an available review outcome.")
    rationale = rationale.strip()
    if not rationale or len(rationale) > 2000:
        raise ValidationError(
            "Provide review evidence between 1 and 2,000 characters."
        )
    return rationale


def _append_data_decision(
    extract_id: int, record_id: int, status: str, rationale: str, user_id: int,
    *, finding: str | None = None, remember: bool = False, reused_from_id: int | None = None,
    carried_forward: bool = False,
) -> ForecastDataDecision:
    decision = ForecastDataDecision(
        record_id=record_id,
        status=status,
        rationale=rationale,
        reviewed_by_id=user_id,
        remember=remember,
        reused_from_id=reused_from_id,
    )
    db.session.add(decision)
    db.session.add(
        AuditLog(
            user_id=user_id,
            action="forecast_data_decision_saved",
            resource="forecast_data_record",
            details=json.dumps(
                {
                    "extract_id": extract_id,
                    "record_id": record_id,
                    "status": status,
                    "rationale": rationale,
                    "remember": remember,
                    "reused_from_id": reused_from_id,
                    **({"carried_forward": True} if carried_forward else {}),
                    **({"finding": finding} if finding else {}),
                }
            ),
        )
    )
    return decision


def save_data_decision(
    record_id: int, status: str, rationale: str, user_id: int, *,
    capture_identity: str | None = None, remember: bool = False,
) -> ForecastDataDecision:
    """Append evidence without changing the saved values or findings."""
    rationale = _review_rationale(status, rationale)
    record = db.session.get(ForecastDataRecord, record_id)
    if record is None:
        raise NotFoundError("The saved data record does not exist.")
    if not review_findings(record.findings):
        raise ValidationError("This saved record has no findings to review.")
    _lock_extract(record.extract_id, capture_identity)
    decision = _append_data_decision(record.extract_id, record.id, status, rationale, user_id, remember=remember)
    db.session.commit()
    return decision


def save_data_decisions(
    extract_id: int, reviews: list[tuple[int, str, str, bool]], user_id: int, *,
    capture_identity: str,
) -> list[ForecastDataDecision]:
    """Validate all reviews and append them in one transaction."""
    record_ids = {record_id for record_id, _, _, _ in reviews}
    if not 1 <= len(reviews) <= MAX_PAGE_REVIEWS or len(record_ids) != len(reviews):
        raise ValidationError(f"Submit 1 to {MAX_PAGE_REVIEWS} distinct saved rows.")
    cleaned = []
    for record_id, status, rationale, remember in reviews:
        try:
            cleaned.append((record_id, status, _review_rationale(status, rationale), remember))
        except ValidationError as exc:
            raise ValidationError(f"Saved row {record_id}: {exc}") from exc
    _lock_extract(extract_id, capture_identity)
    records = {record.id: record for record in db.session.scalars(
        select(ForecastDataRecord).where(
            ForecastDataRecord.extract_id == extract_id,
            ForecastDataRecord.id.in_(record_ids),
            has_review_findings(),
        )
    )}
    if records.keys() != record_ids:
        db.session.rollback()
        raise ValidationError("Every reviewed row must belong to this extract and have findings.")
    decisions = [
        _append_data_decision(extract_id, record_id, status, rationale, user_id, remember=remember)
        for record_id, status, rationale, remember in cleaned
    ]
    db.session.commit()
    return decisions


def record_signature(data, findings, *, include_customer_name=True):
    excluded = {"id", "imported_at"}
    if not include_customer_name:
        excluded.add("customer_name")
    return json.dumps(
        {"data": {key: value for key, value in data.items() if key not in excluded},
         "findings": sorted(findings)},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True,
    )


def review_suggestions(extract: ForecastDataExtract, records: list[ForecastDataRecord]) -> dict[int, tuple[ForecastDataDecision, ForecastDataExtract]]:
    """Find explicit prior decisions only when the entire captured order is unchanged."""
    targets = [
        record for record in records
        if review_findings(record.findings) and not record.decisions
        and all(record.data.get(key) is not None for key in ("order_num", "order_line", "rel_num"))
    ]
    if not targets:
        return {}
    orders = {record.data["order_num"] for record in targets}
    latest = select(
        ForecastDataDecision.record_id, func.max(ForecastDataDecision.id).label("decision_id"),
    ).group_by(ForecastDataDecision.record_id).subquery()
    reviewed = db.session.execute(
        select(ForecastDataRecord, ForecastDataExtract, ForecastDataDecision)
        .join(ForecastDataExtract, ForecastDataRecord.extract_id == ForecastDataExtract.id)
        .join(latest, latest.c.record_id == ForecastDataRecord.id)
        .join(ForecastDataDecision, ForecastDataDecision.id == latest.c.decision_id)
        .where(
            ForecastDataExtract.id < extract.id,
            ForecastDataExtract.source == extract.source,
            ForecastDataExtract.rules_version == extract.rules_version,
            ForecastDataRecord.data["order_num"].as_integer().in_(orders),
        )
    ).all()
    reviewed = [
        (record, previous, decision) for record, previous, decision in reviewed
        if previous.source_settings.get("capture_environment") == extract.source_settings.get("capture_environment")
    ]
    if not any(decision.remember for _, _, decision in reviewed):
        return {}
    previous_ids = {previous.id for _, previous, _ in reviewed}
    rows = db.session.execute(
        select(ForecastDataRecord, ForecastDataExtract)
        .join(ForecastDataExtract, ForecastDataRecord.extract_id == ForecastDataExtract.id)
        .where(
            ForecastDataExtract.id.in_(previous_ids | {extract.id}),
            ForecastDataRecord.data["order_num"].as_integer().in_(orders),
        ).order_by(ForecastDataExtract.id.desc(), ForecastDataRecord.id)
    ).all()
    grouped = defaultdict(list)
    extracts = {}
    for record, previous in rows:
        if previous.source_settings.get("capture_environment") != extract.source_settings.get("capture_environment"):
            continue
        grouped[(previous.id, record.data.get("order_num"))].append(record)
        extracts[previous.id] = previous

    signatures = {
        (*key, include_name): sorted(
            record_signature(record.data, record.findings, include_customer_name=include_name)
            for record in group
        )
        for key, group in grouped.items()
        for include_name in (False, True)
    }
    suggestions = {}
    for target in targets:
        order = target.data["order_num"]
        for previous_id in sorted((key[0] for key in grouped if key[1] == order and key[0] < extract.id), reverse=True):
            include_name = (
                "customer_name" in extract.source_settings.get("fields", ())
                and "customer_name" in extracts[previous_id].source_settings.get("fields", ())
            )
            current = signatures.get((extract.id, order, include_name))
            target_signature = record_signature(target.data, target.findings, include_customer_name=include_name)
            if not current or current.count(target_signature) != 1:
                continue
            previous_signatures = signatures[(previous_id, order, include_name)]
            if previous_signatures != current:
                continue
            previous = next(record for record in grouped[(previous_id, order)]
                            if record_signature(record.data, record.findings, include_customer_name=include_name) == target_signature)
            if previous.decisions:
                decision = previous.decisions[0]
                if decision.remember:
                    suggestions[target.id] = (decision, extracts[previous_id])
                break
    return suggestions


def confirm_review_suggestions(
    extract_id: int, selections: list[tuple[int, int]], user_id: int, *, capture_identity: str,
) -> int:
    """Confirm current suggestions atomically; never overwrite existing reviews."""
    record_ids = {record_id for record_id, _ in selections}
    if not 1 <= len(selections) <= MAX_PAGE_REVIEWS or len(record_ids) != len(selections):
        raise ValidationError(f"Select 1 to {MAX_PAGE_REVIEWS} distinct suggested reviews.")
    records = list(db.session.scalars(select(ForecastDataRecord).where(
        ForecastDataRecord.extract_id == extract_id, ForecastDataRecord.id.in_(record_ids),
    )))
    extract = db.session.get(ForecastDataExtract, extract_id)
    if extract is None:
        raise NotFoundError("The saved VA05 extract does not exist.")
    orders = {record.data.get("order_num") for record in records if record.data.get("order_num") is not None}
    previous_ids = db.session.scalars(
        select(ForecastDataExtract.id).join(ForecastDataRecord).where(
            ForecastDataExtract.id < extract_id,
            ForecastDataExtract.source == extract.source,
            ForecastDataExtract.rules_version == extract.rules_version,
            ForecastDataRecord.data["order_num"].as_integer().in_(orders),
        ).distinct().order_by(ForecastDataExtract.id)
    )
    for previous_id in previous_ids:
        _lock_extract(previous_id, None)
    extract = _lock_extract(extract_id, capture_identity)
    db.session.expire_all()
    extract = db.session.get(ForecastDataExtract, extract_id)
    suggestions = review_suggestions(extract, records)
    if len(records) != len(record_ids) or any(
        record_id not in suggestions or suggestions[record_id][0].id != decision_id
        for record_id, decision_id in selections
    ):
        db.session.rollback()
        raise ValidationError("A suggestion or review has changed. Check the current suggestions before confirming.")
    for record_id, decision_id in selections:
        decision = suggestions[record_id][0]
        _append_data_decision(
            extract.id, record_id, decision.status, decision.rationale, user_id,
            remember=True, reused_from_id=decision_id,
        )
    db.session.commit()
    return len(selections)


@dataclass(frozen=True)
class FindingReviewPreview:
    count: int
    reviewed: int
    revision: int


def _finding_review_targets(
    extract_id: int, finding: str, *, unreviewed_only: bool, record_ids: list[int] | None,
):
    targets = select(
        ForecastDataRecord.id, func.max(ForecastDataDecision.id).label("latest_decision"),
    ).outerjoin(ForecastDataDecision, ForecastDataDecision.record_id == ForecastDataRecord.id).where(
        ForecastDataRecord.extract_id == extract_id,
        ForecastDataRecord.has_findings.is_(True),
        finding_matches(finding),
    ).group_by(ForecastDataRecord.id)
    if record_ids is not None:
        targets = targets.where(matching_record_ids(record_ids))
    if unreviewed_only:
        targets = targets.having(func.count(ForecastDataDecision.id) == 0)
    return targets


def preview_finding_reviews(
    extract_id: int, finding: str, *, unreviewed_only: bool, record_ids: list[int] | None = None,
) -> FindingReviewPreview:
    targets = _finding_review_targets(
        extract_id, finding, unreviewed_only=unreviewed_only, record_ids=record_ids,
    ).subquery()
    return FindingReviewPreview(*db.session.execute(select(
        func.count(), func.count(targets.c.latest_decision),
        func.coalesce(func.max(targets.c.latest_decision), 0),
    ).select_from(targets)).one())


def save_finding_reviews(
    extract_id: int, finding: str, status: str, rationale: str, user_id: int, *,
    capture_identity: str, unreviewed_only: bool, expected_count: int, expected_revision: int,
    record_ids: list[int] | None = None, remember: bool = False,
) -> int:
    """Append a shared outcome to all matching rows in one transaction."""
    rationale = _review_rationale(status, rationale)
    extract = _lock_extract(extract_id, capture_identity)
    if finding in RETIRED_REVIEW_RULES or finding not in extract.summary["rules"]:
        db.session.rollback()
        raise ValidationError("Choose one saved finding type.")
    targets = db.session.execute(
        _finding_review_targets(
            extract_id, finding, unreviewed_only=unreviewed_only, record_ids=record_ids,
        ),
    ).all()
    revision = max((latest or 0 for _, latest in targets), default=0)
    if not targets or len(targets) != expected_count or revision != expected_revision:
        db.session.rollback()
        raise ValidationError("The review list changed. Check the current outcomes before confirming again.")
    for record_id, _ in targets:
        _append_data_decision(extract_id, record_id, status, rationale, user_id, finding=finding, remember=remember)
    db.session.commit()
    return len(targets)
