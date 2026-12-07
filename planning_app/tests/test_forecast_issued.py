import runpy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.forecasting.data_quality import delete_unreviewed_extract
from app.forecasting.models import ForecastDataExtract, ForecastExperiment, ForecastIssuedPrediction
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
