import runpy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.forecasting.data_quality import delete_unreviewed_extract
from app.forecasting.forecast_cohort import (
    COHORT_NAME, FROZEN_SETTINGS, VARIABLE_SETTINGS, cohort_settings, issue_cohort, start_cohort_run,
)
from app.forecasting.models import ForecastDataExtract, ForecastExperiment, ForecastIssuedPrediction
from app.forecasting.tuning_config import RollingSettings
from app.forecasting.weekly_intake import REQUIRED_FIELDS
from .conftest import login


def saved_extract(db_session):
    extract = ForecastDataExtract(
        captured_at=datetime(2026, 12, 1, tzinfo=timezone.utc), source="bskyVA05v1",
        rules_version="test", row_count=0, content_hash="b" * 64,
        source_settings={"capture_environment": "testing", "fields": list(REQUIRED_FIELDS)},
        summary={"rules": {}, "counts": {}, "flagged_rows": 0},
    )
    db_session.add(extract)
    db_session.commit()
    return extract


def next_monday():
    today = datetime.now(timezone.utc).date()
    return today + timedelta(days=7 - today.weekday())


def test_issued_forecasts_are_timestamped_provenanced_and_append_only(
    db_session, client, planner_user, viewer_user,
):
    extract = saved_extract(db_session)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash,
        requested_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc),
        status="completed", kind="tuning", result={"kind": "tuning", "schema": "rolling-v1"},
    )
    db_session.add(run)
    db_session.commit()

    login(client, viewer_user.email, "Viewer!Pass1234")
    endpoint = f"/ai-tools/forecasts/issued?extract_id={extract.id}"
    assert client.get(endpoint).status_code == 200
    assert client.post(f"/ai-tools/forecasts/issued/{extract.id}", data={}).status_code == 403

    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    response = client.post(f"/ai-tools/forecasts/issued/{extract.id}", data={
        "capture_identity": extract.capture_identity,
        "method": "Combined candidate",
        "target_week_start": next_monday().isoformat(),
        "forecast_gbp": "-123,456.78",
        "experiment_id": str(run.id),
    })
    assert response.status_code == 302
    entry = ForecastIssuedPrediction.query.one()
    assert entry.extract_hash == extract.content_hash
    assert entry.experiment_id == run.id
    assert entry.forecast_gbp == Decimal("-123456.78")
    issued_at = entry.issued_at
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=timezone.utc)
    assert datetime.now(timezone.utc) - issued_at < timedelta(minutes=1)
    assert AuditLog.query.filter_by(action="forecast_issued_prediction_saved").count() == 1

    html = client.get(endpoint).get_data(as_text=True)
    assert "Combined candidate" in html
    assert "-123,456.78" in html
    assert extract.content_hash in html
    assert ForecastIssuedPrediction.query.count() == 1


def test_extract_with_unlinked_issued_forecast_cannot_be_deleted(db_session, planner_user):
    extract = saved_extract(db_session)
    db_session.add(ForecastIssuedPrediction(
        extract_id=extract.id, extract_hash=extract.content_hash, method="Candidate",
        target_week_start=next_monday(), forecast_gbp=Decimal("100"),
        issued_at=datetime.now(timezone.utc), issued_by_id=planner_user.id,
    ))
    db_session.commit()
    with pytest.raises(ValidationError, match="issued forecast records"):
        delete_unreviewed_extract(extract.id, planner_user.id, extract.capture_identity)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("target_week_start", "2026-12-08", "Monday"),
        ("target_week_start", "2026-12-07", "before the target week starts"),
        ("forecast_gbp", "123.456", "two decimal places"),
    ],
)
def test_issued_forecast_rejects_invalid_target_or_amount(
    db_session, client, planner_user, field, value, message,
):
    extract = saved_extract(db_session)
    values = {
        "capture_identity": extract.capture_identity,
        "method": "Candidate",
        "target_week_start": next_monday().isoformat(),
        "forecast_gbp": "100.00",
    }
    values[field] = value
    login(client, planner_user.email, "Planner!Pass1234")
    response = client.post(
        f"/ai-tools/forecasts/issued/{extract.id}", data=values, follow_redirects=True,
    )
    assert message.encode() in response.data
    assert ForecastIssuedPrediction.query.count() == 0


def test_issued_forecast_run_must_be_completed_rolling_run_from_same_extract(
    db_session, client, planner_user,
):
    extract = saved_extract(db_session)
    other_extract = saved_extract(db_session)
    run = ForecastExperiment(
        extract_id=other_extract.id, extract_hash=other_extract.content_hash,
        requested_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc),
        status="completed", kind="tuning", result={"kind": "tuning", "schema": "rolling-v1"},
    )
    db_session.add(run)
    db_session.commit()
    login(client, planner_user.email, "Planner!Pass1234")
    response = client.post(
        f"/ai-tools/forecasts/issued/{extract.id}",
        data={
            "capture_identity": extract.capture_identity, "method": "Candidate",
            "target_week_start": next_monday().isoformat(), "forecast_gbp": "100",
            "experiment_id": str(run.id),
        },
        follow_redirects=True,
    )
    assert b"completed rolling run from this extract" in response.data
    assert ForecastIssuedPrediction.query.count() == 0


def test_issued_forecast_migration_round_trip():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "dfa94d37bc16_add_issued_forecast_log.py"
    migration = runpy.run_path(str(path))
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE forecast_data_extracts (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE forecast_experiments (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration["upgrade"]()
            assert "forecast_issued_predictions" in sa.inspect(conn).get_table_names()
            migration["downgrade"]()
            assert "forecast_issued_predictions" not in sa.inspect(conn).get_table_names()


def test_issued_forecast_cohort_migration_round_trip():
    versions = Path(__file__).parents[1] / "migrations" / "versions"
    create = runpy.run_path(str(versions / "dfa94d37bc16_add_issued_forecast_log.py"))
    cohort = runpy.run_path(str(versions / "b83e5d1c2a47_add_issued_forecast_cohort.py"))
    import sqlalchemy as sa
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE forecast_data_extracts (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE forecast_experiments (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(conn)):
            create["upgrade"]()
            cohort["upgrade"]()
            columns = {column["name"] for column in sa.inspect(conn).get_columns("forecast_issued_predictions")}
            assert "cohort" in columns
            cohort["downgrade"]()
            columns = {column["name"] for column in sa.inspect(conn).get_columns("forecast_issued_predictions")}
            assert "cohort" not in columns


ISSUE_DAY = datetime(2026, 12, 7, 10, tzinfo=timezone.utc)


def cohort_run(db_session, *, captured_at=datetime(2026, 12, 7, 7, tzinfo=timezone.utc), **changes):
    extract = ForecastDataExtract(
        captured_at=captured_at, source="bskyVA05v1",
        rules_version="test", row_count=1, content_hash="d" * 64,
        source_settings={
            "capture_environment": "testing", "fields": list(REQUIRED_FIELDS),
            "order_date_from": "2021-01-01", "order_date_to": captured_at.date().isoformat(),
        },
        summary={"rules": {}, "counts": {}, "flagged_rows": 0},
    )
    db_session.add(extract)
    db_session.flush()
    first_week = captured_at.date() - timedelta(days=captured_at.weekday())
    settings = {**cohort_settings(extract), **changes}
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash,
        requested_at=captured_at, finished_at=captured_at, status="completed", kind="tuning",
        display_summary={"settings": settings},
        result={
            "kind": "tuning", "schema": "rolling-v1", "event_types": [], "settings": settings,
            "forecasts": [
                {
                    "week_start": (first_week + timedelta(weeks=offset)).isoformat(),
                    "predictions": {
                        "combined": str(250000 + offset * 1000.555), "seasonal_naive": "240000.004",
                        "regression": "1",
                    },
                }
                for offset in range(12)
            ],
        },
    )
    db_session.add(run)
    db_session.commit()
    return extract, run


def test_cohort_settings_round_trip_through_the_rolling_parser(db_session):
    extract, _ = cohort_run(db_session)

    parsed = RollingSettings.parse(cohort_settings(extract)).as_dict()

    assert {key: value for key, value in parsed.items() if key not in VARIABLE_SETTINGS} == FROZEN_SETTINGS
    assert parsed["evaluation_end"] == "2026-12-06"


def test_issue_cohort_records_both_methods_for_future_weeks_once_per_monday(db_session, planner_user):
    extract, run = cohort_run(db_session)

    entries = issue_cohort(run.id, planner_user.id, now=ISSUE_DAY)

    assert len(entries) == 22
    assert {entry.method for entry in entries} == {"Combined", "same-week-last-year"}
    assert {entry.cohort for entry in entries} == {COHORT_NAME}
    assert {entry.experiment_id for entry in entries} == {run.id}
    leads = sorted({(entry.target_week_start - ISSUE_DAY.date()).days for entry in entries})
    assert leads == list(range(7, 78, 7))
    first = next(entry for entry in entries if entry.method == "Combined" and entry.target_week_start == date(2026, 12, 14))
    assert first.forecast_gbp == Decimal("251000.56")
    assert AuditLog.query.filter_by(action="forecast_cohort_issued").count() == 1
    with pytest.raises(ValidationError, match="already been issued today"):
        issue_cohort(run.id, planner_user.id, now=ISSUE_DAY + timedelta(hours=2))
    assert ForecastIssuedPrediction.query.count() == 22


@pytest.mark.parametrize(
    ("changes", "now", "message"),
    [
        ({}, ISSUE_DAY + timedelta(days=1), "Mondays only"),
        ({"horizon": 13}, ISSUE_DAY, "differ from the frozen"),
        ({"planned_growth": 10.0}, ISSUE_DAY, "differ from the frozen"),
        ({"evaluation_end": "2026-11-29"}, ISSUE_DAY, "last completed week"),
        ({}, ISSUE_DAY + timedelta(days=7), "Capture the extract on the issue day"),
    ],
)
def test_issue_cohort_rejects_runs_outside_the_frozen_protocol(
    db_session, planner_user, changes, now, message,
):
    _, run = cohort_run(db_session, **changes)

    with pytest.raises(ValidationError, match=message):
        issue_cohort(run.id, planner_user.id, now=now)
    assert ForecastIssuedPrediction.query.count() == 0


def test_issue_cohort_and_cohort_runs_require_the_latest_extract(db_session, planner_user):
    extract, run = cohort_run(db_session)
    saved_extract(db_session)

    with pytest.raises(ValidationError, match="latest saved extract"):
        issue_cohort(run.id, planner_user.id, now=ISSUE_DAY)
    with pytest.raises(ValidationError, match="latest saved extract"):
        start_cohort_run(extract.id, extract.capture_identity, planner_user.id)


def test_frozen_cohort_runs_do_not_count_against_the_sealed_test(db_session):
    from app.forecasting.experiments import sealed_state
    extract, run = cohort_run(db_session)
    changed = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, requested_at=run.requested_at,
        status="completed", kind="tuning",
        display_summary={"settings": {**run.display_summary["settings"], "horizon": 13}},
    )
    db_session.add(changed)
    db_session.flush()

    state = sealed_state(extract)

    assert state["cohort"] == [run.id]
    assert [item["id"] for item in state["overlaps"]] == [changed.id]


def test_issued_log_lists_frozen_runs_with_issue_action(db_session, client, planner_user):
    extract, run = cohort_run(db_session)
    _, changed = cohort_run(db_session, horizon=13)

    login(client, planner_user.email, "Planner!Pass1234")
    html = client.get(f"/ai-tools/forecasts/issued?extract_id={extract.id}").get_data(as_text=True)

    assert f"Frozen cohort {COHORT_NAME}" in html
    assert f"Issue cohort from run {run.id}" in html
    assert f"Issue cohort from run {changed.id}" not in html
