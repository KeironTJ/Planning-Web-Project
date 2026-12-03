from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.forecasting.customer_review import review_customer_changes
from app.forecasting.models import ForecastDataExtract, ForecastDataNote, ForecastDataRecord, ForecastExperiment
from app.forecasting.weekly_intake import REQUIRED_FIELDS
from .conftest import login


def observations():
    rows = []
    for index in range(35):
        day = date(2024, 1, 1) + timedelta(weeks=index)
        if day == date(2024, 5, 13):
            continue
        for offset, (customer, amount) in enumerate((
            ("A", 10 if day < date(2024, 4, 26) else 20),
            ("B", 20 if day < date(2024, 7, 7) else 0),
            ("O", 30), (None, 5),
        )):
            rows.append({
                "order_num": index * 10 + offset, "order_line": 1, "rel_num": 1,
                "assembly_seq": 0, "customer_id": customer, "customer_name": customer,
                "order_date": day.isoformat(), "release_price_gbp": str(amount),
                "void_line": day == date(2024, 5, 20),
            })
    # Assembly observations must not change the main-row customer or value.
    rows.append({**rows[0], "assembly_seq": 1, "customer_id": "O", "release_price_gbp": "999"})
    # Conflicting main-row customer labels retain one value in the unattributed bucket.
    conflict = {**rows[0], "order_num": 9999, "customer_id": "A", "release_price_gbp": "7"}
    rows.extend([conflict, {**conflict, "customer_id": "B"}])
    return rows


def review(rows=None, **changes):
    kwargs = dict(
        customer_a={"A"}, customer_b={"B"}, start=date(2024, 1, 1), end=date(2024, 9, 1),
        change=date(2024, 4, 26), exit_date=date(2024, 7, 7),
    )
    return review_customer_changes(
        observations() if rows is None else rows, date(2024, 9, 3),
        (date(2024, 1, 1), date(2024, 9, 3)), **{**kwargs, **changes},
    )


def test_customer_sets_reconcile_and_preserve_missing_versus_recorded_zero():
    result = review()
    by_start = {item["week"].start: item for item in result["weekly"]}
    first = by_start[date(2024, 1, 1)]
    assert first["a"] == 10 and first["b"] == 20
    assert first["unattributed"] == 12 and first["company"] == 72
    for item in result["weekly"]:
        if item["company"] is not None:
            assert sum(item[key] for key in ("a", "b", "other", "unattributed")) == item["company"]
    missing = by_start[date(2024, 5, 13)]
    assert missing["company"] is None and missing["a"] is None and not missing["eligible"]
    voided = by_start[date(2024, 5, 20)]
    assert voided["company"] == 0 and voided["eligible"]
    assert by_start[date(2024, 4, 22)]["boundary"] and not by_start[date(2024, 4, 22)]["eligible"]
    assert by_start[date(2024, 7, 1)]["boundary"] and not by_start[date(2024, 7, 1)]["eligible"]
    assert result["segments"][0]["averages"]["a"] == 10
    assert result["segments"][2]["averages"]["a"] == 20
    assert result["segments"][2]["changes"]["a"] == 100
    assert result["segments"][2]["averages"]["b"] == 0


def test_customer_history_keeps_identical_financial_week_numbers_in_separate_years():
    rows = observations()
    rows.append({
        **rows[0], "order_num": 10000, "order_date": "2025-01-06", "release_price_gbp": "99",
    })
    result = review_customer_changes(
        rows, date(2025, 1, 14), (date(2024, 1, 1), date(2025, 1, 14)),
        customer_a={"A"}, customer_b={"B"}, start=date(2024, 1, 1), end=date(2025, 1, 12),
        change=date(2024, 4, 26), exit_date=date(2024, 7, 7),
    )
    by_start = {item["week"].start: item for item in result["weekly"]}
    assert by_start[date(2024, 1, 1)]["a"] == 10
    assert by_start[date(2025, 1, 6)]["a"] == 99


def test_shutdown_gaps_use_saved_run_events_and_exclusions_outside_review_dates():
    run_result = {
        "settings": {"evaluation_start": "2024-01-01", "evaluation_end": "2024-09-01", "horizon": 4},
        "events": [
            {"event_type": "shutdown", "scope": "all", "start": "2024-01-01", "end": "2024-01-01"},
            {"event_type": "shutdown", "scope": "all", "start": "2024-05-13", "end": "2024-05-26"},
        ],
        "predictions": [{"target": "2024-01-01"}, {"target": "2024-05-20"}],
        "excluded": [{"origin": "2024-05-13", "target": "2024-05-13", "reason": "Target actual unavailable"}],
    }
    result = review(run_result=run_result, start=date(2024, 4, 1))
    gaps = result["gaps"]
    assert len(gaps) == 3 and gaps[0]["week"].start == date(2024, 1, 1)
    assert gaps[1]["source_rows"] == 0 and not gaps[1]["scored"]
    assert "Target actual unavailable" in gaps[1]["reasons"][0]
    assert gaps[2]["source_rows"] == 4 and gaps[2]["scored"]


@pytest.mark.parametrize("changes", [
    {"customer_a": {"unknown"}}, {"customer_b": {"A"}}, {"customer_a": set()},
    {"change": date(2024, 8, 1)}, {"end": date(2024, 10, 1)},
])
def test_review_rejects_ambiguous_sets_and_dates(changes):
    with pytest.raises(ValueError):
        review(**changes)


def test_customer_review_web_permissions_context_and_validation(db_session, client, planner_user, viewer_user):
    rows = observations()
    extract = ForecastDataExtract(
        captured_at=datetime(2024, 9, 3, tzinfo=timezone.utc), source="test", rules_version="test",
        row_count=len(rows), content_hash="c" * 64,
        source_settings={"fields": list(REQUIRED_FIELDS | {"customer_id", "customer_name"}),
                         "order_date_from": "2024-01-01", "order_date_to": "2024-09-03"},
        summary={},
    )
    db_session.add(extract)
    db_session.flush()
    db_session.add_all([
        ForecastDataRecord(extract_id=extract.id, source_row_id=i + 1, data=row, findings=[], has_findings=False)
        for i, row in enumerate(rows)
    ])
    db_session.commit()
    endpoint = f"/ai-tools/data-readiness/extracts/{extract.id}/customer-changes"
    assert client.get(endpoint).status_code == 302
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.get(endpoint).status_code == 200
    query = dict(customer_a="A", customer_b="B", label_a="Synthetic A", label_b="Synthetic B",
                 change="2024-04-26", exit_date="2024-07-07", start="2024-01-01", end="2024-09-01")
    response = client.get(endpoint, query_string=query)
    assert response.status_code == 200
    for text in (b"Average weekly recorded net GBP", b"+100.0%", b"Shutdown coverage", b"Unavailable (not zero)"):
        assert text in response.data
    assert b"Save as extract note" not in response.data
    assert client.get(endpoint, query_string={**query, "customer_b": "A"}).status_code == 400
    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    response = client.get(endpoint, query_string=query)
    assert b"Save as extract note" in response.data
    assert ForecastExperiment.query.count() == 0
    client.post(f"/ai-tools/data-readiness/extracts/{extract.id}/notes", data={
        "capture_identity": extract.capture_identity,
        "body": "User-supplied review context: A/B, change 2024-04-26, exit 2024-07-07; not independently verified.",
    })
    assert ForecastDataNote.query.one().author_id == planner_user.id
    assert ForecastDataRecord.query.filter_by(extract_id=extract.id).count() == len(rows)
