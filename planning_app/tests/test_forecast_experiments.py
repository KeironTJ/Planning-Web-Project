import json
import re
import runpy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.core.exceptions import ValidationError
from app.forecasting.data_quality import delete_unreviewed_extract
from app.forecasting.experiments import (
    _execute_experiment, backfill_display_summaries, start_experiment,
)
from app.forecasting.models import (
    ForecastBusinessEvent, ForecastDataExtract, ForecastDataRecord, ForecastExperiment,
    ForecastIssuedPrediction,
)
from app.forecasting.weekly_intake import REQUIRED_FIELDS
from app.planning.workorder_plan.models import CustomerGroup
from app.sales.orders.models import SalesOrder
from .conftest import login


def saved_extract(db_session):
    extract = ForecastDataExtract(
        captured_at=datetime(2026, 11, 25, tzinfo=timezone.utc), source="bskyVA05v1",
        rules_version="test", row_count=0, content_hash="a" * 64,
        source_settings={"capture_environment": "testing", "fields": list(REQUIRED_FIELDS)},
        summary={"rules": {}, "counts": {}, "flagged_rows": 0},
    )
    db_session.add(extract)
    db_session.commit()
    return extract


def sample_result():
    rows = [
        {"week": 1, "week_start": "2021-01-04", "actual": "100", "previous_week": "90",
         "four_week_mean": "110", "regression": "95", "arima": "80",
         "gradient_boosting": "100", "training_rows": 20},
        {"week": 1, "week_start": "2022-01-03", "actual": "200", "previous_week": "190",
         "four_week_mean": "210", "regression": "195", "arima": "250",
         "gradient_boosting": "200", "training_rows": 50},
    ]
    return {
        "analysis_rules": "test", "python": "test", "scikit_learn": "test", "statsmodels": "test",
        "code_sha256": {"test.py": "a" * 64}, "settings": {"lookback": 4},
        "completed_weeks": 2, "unavailable_weeks": [], "quality_flagged_weeks": [],
        "outliers": [], "scenarios": [
            {"label": label, "insufficient_training": 0, "forecasts": rows}
            for label in ("All", "No flags", "No outliers", "Neither")
        ],
    }


def sample_tuning_result():
    return {
        "kind": "tuning", "analysis_rules": "test", "python": "test",
        "scikit_learn": "test", "statsmodels": "test", "code_sha256": {"test.py": "a" * 64},
        "validation_start": "2025-01-06", "validation_end": "2026-07-05",
        "test_start": "2026-07-06", "test_end": "2026-11-29",
        "validation_weeks": 78, "test_weeks": 21, "excluded_weeks": [],
        "candidates": [{
            "model": "Linear regression", "selected": {"fit_intercept": True},
            "results": [
                {"settings": {"fit_intercept": True}, "wape": "20"},
                {"settings": {"fit_intercept": False}, "error": "did not converge"},
            ],
        }],
        "test": [{"model": "Linear regression", "variant": "Tuned", "weeks": 21,
                  "wape": "19", "mae": "10", "bias": "-2"}],
        "forecast_training_rows": 292,
        "forecasts": [
            {"week_start": "2026-11-30", "week_end": "2026-12-06",
             "predictions": {"regression": "123"}},
        ],
    }


def test_tuning_run_is_separate_from_comparisons_and_respects_permissions(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    extract = saved_extract(db_session)
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    invalid = client.post(endpoint, data={
        "capture_identity": extract.capture_identity, "shutdown_periods": "2026-12-27,2026-12-21",
    }, follow_redirects=True)
    assert b"start date must not be after" in invalid.data
    response = client.post(endpoint, data={
        "capture_identity": extract.capture_identity, "shutdown_periods": "2026-12-21,2027-01-03",
    })
    assert response.status_code == 302
    run = db_session.get(ForecastExperiment, launched[0])
    assert run.result == {
        "kind": "tuning", "shutdown_periods": [["2026-12-21", "2027-01-03"]],
        "event_types": [], "events": [],
    } and run.status == "queued"
    with pytest.raises(ValidationError, match="already running"):
        start_experiment(extract.id, extract.capture_identity, planner_user.id)
    periods_seen = []
    def tuning_result(extract, periods, *, events, event_types):
        periods_seen.extend(periods)
        assert events == () and event_types == frozenset()
        return sample_tuning_result()
    monkeypatch.setattr("app.forecasting.experiments._tuning_result_for_extract", tuning_result)
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed" and run.active_key is None
    assert run.kind == "tuning" and run.display_summary is not None
    assert ForecastIssuedPrediction.query.count() == 0
    assert periods_seen[0][0].isoformat() == "2026-12-21"

    planner_page = client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&new=1"
    ).get_data(as_text=True)
    assert "SARIMAX (rolling order search)" in planner_page

    client.get("/auth/logout")
    login(client, viewer_user.email, "Viewer!Pass1234")
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").get_data(as_text=True)
    assert "December development forecasts" in html
    assert "No legacy shutdown dates configured" in html
    assert "19.00%" in html and "123.00" in html and "did not converge" in html
    assert "Research runs use a saved development extract" in html
    assert "not an untouched final holdout" not in html
    assert 'aria-current="page">4. Model research' in html
    assert "never issue or change a live forecast" in html
    comparison = client.get(f"/ai-tools/workflow/experiments?extract_id={extract.id}")
    assert b"No saved comparison for this extract" in comparison.data
    assert b"No completed comparisons" in client.get("/ai-tools/experiments/history").data
    result = sample_tuning_result()
    result["year_end_backtest"] = {
        "scores": [{"model": "Gradient boosting", "weeks": 18, "wape": "30", "mae": "10", "bias": "2"}],
        "excluded": ["2025-12-29: actual unavailable or flagged"],
    }
    result["shutdown_periods"] = [{"start": "2026-12-01", "end": "2026-12-02"}]
    result["forecasts"][0]["shutdown"] = True
    result["forecasts"][0]["predictions"]["gradient_boosting_seasonal"] = "80"
    run.result = result
    db_session.commit()
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").get_data(as_text=True)
    assert "Year-end recursive comparison" in html and "30.00%" in html
    assert "Configured overlap" in html and "Gradient boosting + seasonal cycle" in html
    assert "2025-12-29: actual unavailable or flagged" in html
    assert client.post(endpoint, data={"capture_identity": extract.capture_identity}).status_code == 403


def test_run_is_recorded_once_across_requests_and_completion_is_viewable(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    extract = saved_extract(db_session)
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/{extract.id}/start"
    response = client.post(endpoint, data={"capture_identity": extract.capture_identity})
    assert response.status_code == 302
    run = db_session.get(ForecastExperiment, launched[0])
    assert (run.status, run.extract_hash) == ("queued", extract.content_hash)
    duplicate = client.post(endpoint, data={"capture_identity": extract.capture_identity}, follow_redirects=True)
    assert b"Another model experiment is already running" in duplicate.data
    assert len(launched) == 1
    another_extract = saved_extract(db_session)
    with pytest.raises(ValidationError, match="already running"):
        start_experiment(another_extract.id, another_extract.capture_identity, planner_user.id)
    app.config["APP_ENVIRONMENT"] = "production"
    try:
        assert client.post(endpoint, data={"capture_identity": extract.capture_identity}).status_code == 403
    finally:
        app.config["APP_ENVIRONMENT"] = "testing"
    with pytest.raises(ValidationError, match="model experiments"):
        delete_unreviewed_extract(extract.id, planner_user.id, extract.capture_identity)
    monkeypatch.setattr("app.forecasting.experiments._result_for_extract", lambda extract: sample_result())
    _execute_experiment(app, run.id)
    db_session.expire_all()
    assert db_session.get(ForecastExperiment, run.id).status == "completed"
    assert db_session.get(ForecastExperiment, run.id).active_key is None

    client.get("/auth/logout")
    login(client, viewer_user.email, "Viewer!Pass1234")
    result = client.get(f"/ai-tools/workflow/experiments?extract_id={extract.id}&run_id={run.id}")
    assert result.status_code == 200
    html = result.get_data(as_text=True)
    assert "Run a comparison, select a method and review its next-week errors." in html
    assert "Development evidence only" not in html
    assert f"Run {run.id} — {run.requested_at.strftime('%d/%m/%Y %H:%M:%S')} UTC — completed" in html
    assert "23.33%" in html
    assert "03/01/2022" in html
    assert "<circle " in html
    assert f"/ai-tools/data-readiness/extracts/{extract.id}/weeks/1?year=2022" in html
    assert "test.py" in html and extract.content_hash in html
    assert "Gradient boosting + financial week" not in html
    assert client.get(
        f"/ai-tools/workflow/experiments?extract_id={extract.id}&model=gradient_boosting_week"
    ).status_code == 400
    result_data = sample_result()
    result_data["settings"]["boosting_week"] = "four lags plus financial week"
    for row in result_data["scenarios"][0]["forecasts"]:
        row["gradient_boosting_week"] = row["gradient_boosting"]
    run.result = result_data
    db_session.commit()
    new_result = client.get(
        f"/ai-tools/workflow/experiments?extract_id={extract.id}&model=gradient_boosting_week"
    )
    assert new_result.status_code == 200
    assert b"Gradient boosting + financial week" in new_result.data
    filtered = client.get(f"/ai-tools/workflow/experiments?extract_id={extract.id}&run_id={run.id}&year=2021")
    assert b"20.00%" in filtered.data and b"03/01/2022" not in filtered.data
    assert client.get(f"/ai-tools/workflow/experiments?extract_id={extract.id}&run_id={run.id}&year=").status_code == 200
    assert client.get(f"/ai-tools/workflow/experiments?extract_id={extract.id}&model=invalid").status_code == 400
    assert client.post(endpoint, data={"capture_identity": extract.capture_identity}).status_code == 403


def test_failed_or_interrupted_runs_release_the_cross_worker_lock(
    app, db_session, planner_user, monkeypatch,
):
    extract = saved_extract(db_session)
    first = start_experiment(extract.id, extract.capture_identity, planner_user.id)
    monkeypatch.setattr("app.forecasting.experiments._result_for_extract",
                        lambda extract: (_ for _ in ()).throw(ValueError("failed fit")))
    _execute_experiment(app, first.id)
    db_session.expire_all()
    first = db_session.get(ForecastExperiment, first.id)
    assert first.status == "failed" and first.active_key is None
    second = start_experiment(extract.id, extract.capture_identity, planner_user.id)
    second.requested_at = datetime.now(timezone.utc) - timedelta(hours=7)
    db_session.commit()
    third = start_experiment(extract.id, extract.capture_identity, planner_user.id)
    db_session.expire_all()
    assert db_session.get(ForecastExperiment, second.id).status == "failed"
    assert third.status == "queued" and third.active_key == "active"
    _execute_experiment(app, second.id)
    db_session.expire_all()
    assert db_session.get(ForecastExperiment, second.id).status == "failed"
    assert db_session.get(ForecastExperiment, third.id).status == "queued"


def test_performance_history_scores_only_common_unchanged_actuals(
    db_session, client, planner_user, viewer_user,
):
    baseline_extract = saved_extract(db_session)
    candidate_extract = saved_extract(db_session)
    candidate_extract.content_hash = "b" * 64
    before = sample_result()
    after = sample_result()
    for scenario in after["scenarios"]:
        scenario["forecasts"] = [
            {**scenario["forecasts"][0], "actual": "120"},
            {**scenario["forecasts"][1], "previous_week": "180"},
            {**scenario["forecasts"][1], "week_start": "2023-01-02", "actual": "300"},
        ]
    now = datetime.now(timezone.utc)
    first = ForecastExperiment(
        extract_id=baseline_extract.id, extract_hash=baseline_extract.content_hash,
        requested_at=now, finished_at=now, status="completed", kind="comparison", result=before,
    )
    second = ForecastExperiment(
        extract_id=candidate_extract.id, extract_hash=candidate_extract.content_hash,
        requested_at=now, finished_at=now, status="completed", kind="comparison", result=after,
    )
    db_session.add_all([first, second])
    db_session.commit()
    endpoint = "/ai-tools/experiments/history"
    assert client.get(endpoint).status_code == 302
    login(client, viewer_user.email, "Viewer!Pass1234")
    response = client.get(endpoint, query_string={
        "baseline": first.id, "candidate": second.id, "scenario": "No flags",
        "baseline_model": "previous_week", "candidate_model": "previous_week",
    })
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Shared dates: 2" in html and "Different actual values: 1 excluded" in html
    assert "Candidate-only weeks: 1" in html and "Different saved extract hashes" in html
    matched = html.split("Results on matching target weeks", 1)[1].split("</section>", 1)[0]
    assert "5.00%" in matched and "10.00%" in matched
    assert f"run_id={first.id}" in html and f"run_id={second.id}" in html
    assert client.get(endpoint, query_string={"baseline": 999999}).status_code == 400
    assert client.get(endpoint, query_string={"baseline_model": "invalid"}).status_code == 400
    assert client.get(endpoint, query_string={"scenario": "invalid"}).status_code == 400

    unavailable = client.get(endpoint, query_string={
        "baseline_model": "gradient_boosting_week",
    }).get_data(as_text=True)
    assert "not in selected run" in unavailable and "No forecasts available" in unavailable
    after["analysis_rules"] = "different"
    second.result = after
    db_session.commit()
    assert "saved analysis rules differ" in client.get(endpoint).get_data(as_text=True)


def test_performance_history_empty_and_single_run(db_session, client, viewer_user):
    login(client, viewer_user.email, "Viewer!Pass1234")
    endpoint = "/ai-tools/experiments/history"
    assert "No completed comparisons" in client.get(endpoint).get_data(as_text=True)
    extract = saved_extract(db_session)
    now = datetime.now(timezone.utc)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash,
        requested_at=now, finished_at=now, status="completed", kind="comparison", result=sample_result(),
    )
    db_session.add(run)
    db_session.commit()
    response = client.get(endpoint)
    assert response.status_code == 200
    assert "Same saved extract hash" in response.get_data(as_text=True)


def test_real_model_run_saves_the_same_predictions_as_cli(app, db_session, planner_user):
    pytest.importorskip("sklearn", reason="optional forecasting dependencies are not installed")
    pytest.importorskip("statsmodels", reason="optional forecasting dependencies are not installed")
    from app.forecasting.weekly_intake import explore_intake_history
    from scripts.weekly_model_comparison import compare_models

    extract = saved_extract(db_session)
    observations = []
    for i in range(36):
        order_date = datetime(2025, 1, 6) + timedelta(weeks=i)
        row = {
            "order_num": i + 1, "order_line": 1, "rel_num": 1, "assembly_seq": 0,
            "order_date": order_date.date().isoformat(),
            "release_price_gbp": str(250000 + i * 1200 + i * 15397 % 32000),
            "void_line": False,
        }
        observations.append(row)
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=i + 1, data=row, findings=[], has_findings=False,
        ))
    extract.row_count = len(observations)
    db_session.commit()
    run = start_experiment(extract.id, extract.capture_identity, planner_user.id)
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed", run.error
    weeks = explore_intake_history(observations, extract.captured_at.date()).weeks
    expected = compare_models([week for week in weeks if not week.partial], skip_exceptions=False)
    saved = run.result["scenarios"][0]["forecasts"]
    assert len(saved) == len(expected.forecasts) > 0
    assert saved[0]["week_start"] == expected.forecasts[0].week_start.isoformat()
    assert saved[0]["arima"] == str(expected.forecasts[0].arima)
    assert saved[0]["gradient_boosting_week"] == str(expected.forecasts[0].gradient_boosting_week)
    assert run.result["code_sha256"]["weekly_model_comparison.py"]


def test_experiment_migration_round_trip():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "be49c128a671_add_forecast_experiments.py"
    migration = runpy.run_path(str(path))
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        conn.execute(sa.text("CREATE TABLE forecast_data_extracts (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration["upgrade"]()
            assert "forecast_experiments" in sa.inspect(conn).get_table_names()
            migration["downgrade"]()
            assert "forecast_experiments" not in sa.inspect(conn).get_table_names()


def test_summary_cache_migration_backfills_experiment_kind():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "4f21c9a7d630_cache_forecast_experiment_summaries.py"
    migration = runpy.run_path(str(path))
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        experiments = sa.Table(
            "forecast_experiments", sa.MetaData(),
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("result", sa.JSON),
        )
        experiments.create(conn)
        conn.execute(experiments.insert(), [
            {"id": 1, "result": {"kind": "tuning", "schema": "rolling-v1"}},
            {"id": 2, "result": {"kind": "comparison"}},
        ])
        with Operations.context(MigrationContext.configure(conn)):
            migration["upgrade"]()
            cached = conn.execute(sa.text(
                "SELECT id, kind, display_summary FROM forecast_experiments ORDER BY id"
            )).all()
            assert [(row.id, row.kind, row.display_summary) for row in cached] == [
                (1, "tuning", None), (2, "comparison", None),
            ]
            migration["downgrade"]()
            assert {column["name"] for column in sa.inspect(conn).get_columns("forecast_experiments")} == {
                "id", "result",
            }


def test_display_summary_backfill_is_idempotent(db_session):
    extract = saved_extract(db_session)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash,
        requested_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc),
        status="completed", kind=None,
        result={
            "kind": "legacy-kind", "schema": "rolling-v1",
            "settings": {"name": "Legacy run", "horizon": 1},
            "scores": [{
                "model": "seasonal_naive", "variant": "Baseline", "group": "Overall",
                "wape": 10.0, "mae": 5.0, "bias": 0.0, "pairs": 1, "weeks": 1,
            }],
            "predictions": [],
        },
    )
    db_session.add(run)
    db_session.commit()

    assert backfill_display_summaries(dry_run=True) == 1
    assert run.display_summary is None
    assert backfill_display_summaries() == 1
    db_session.refresh(run)
    assert run.kind == "tuning"
    assert run.display_summary["settings"]["name"] == "Legacy run"
    assert run.display_summary["scorecard"]["winner"]["model"] == "seasonal_naive"
    assert backfill_display_summaries() == 0


def test_business_event_permissions_validation_and_version_history(db_session, client, planner_user, viewer_user):
    group = CustomerGroup(name="Synthetic planning group")
    db_session.add_all([group, SalesOrder(order_num=1, order_line=1, rel_num=1,
                                         customer_id="C1", customer_name="Test customer", customer_group="E1")])
    db_session.commit()
    login(client, viewer_user.email, "Viewer!Pass1234")
    viewer_page = client.get("/ai-tools/business-events")
    assert viewer_page.status_code == 200
    assert b'id="event-form"' not in viewer_page.data
    assert client.post("/ai-tools/business-events/save", data={}).status_code == 403
    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    values = {"name": "Campaign", "event_type": "promotion", "scope": "planning_group",
              "planning_group_key": str(group.id), "start_date": "2025-03-01", "end_date": "2025-03-07",
              "known_from": "2025-02-01"}
    invalid = client.post("/ai-tools/business-events/save", data={**values, "planning_group_key": "E1"}, follow_redirects=True)
    assert b"Choose an existing customer or customer group" in invalid.data
    invalid = client.post("/ai-tools/business-events/save", data={**values, "end_date": "2025-02-01"}, follow_redirects=True)
    assert invalid.status_code == 400
    assert b"start date must not be after" in invalid.data
    assert b'id="event-form" open' in invalid.data
    assert b'value="Campaign"' in invalid.data
    assert b'value="2025-02-01"' in invalid.data
    assert f'value="{group.id}" selected'.encode() in invalid.data
    client.post("/ai-tools/business-events/save", data=values)
    original = ForecastBusinessEvent.query.one()
    assert original.scope_label == group.name and original.created_by_id == planner_user.id
    client.post("/ai-tools/business-events/save", data={**values, "edit_id": original.id, "name": "Revised"})
    db_session.expire_all()
    revised = ForecastBusinessEvent.query.filter_by(retired_at=None).one()
    assert revised.supersedes_id == original.id and db_session.get(ForecastBusinessEvent, original.id).retired_at
    assert b"already been replaced or retired" in client.post(
        f"/ai-tools/business-events/{original.id}/retire", follow_redirects=True,
    ).data
    page = client.get("/ai-tools/business-events").data
    active, history = page.split(b'id="event-history"', 1)
    assert b"Revised" in active and b"Campaign" not in active
    assert b"Campaign" in history and b"Replaced" in history
    assert b"Confirm retirement" in active and b"Confirm retirement" not in history
    client.post(f"/ai-tools/business-events/{revised.id}/retire")
    assert ForecastBusinessEvent.query.filter_by(retired_at=None).count() == 0


def test_event_snapshot_survives_calendar_changes_and_reaches_worker(
    app, db_session, client, planner_user, monkeypatch,
):
    from app.forecasting.business_events import retire_event, save_event
    extract = saved_extract(db_session)
    event = save_event({"name": "Synthetic shutdown", "event_type": "shutdown", "scope": "all",
                        "start_date": "2025-01-01", "end_date": "2025-01-02"}, planner_user.id)
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    response = client.post(f"/ai-tools/experiments/{extract.id}/tuning", data={
        "capture_identity": extract.capture_identity, "event_types": ["shutdown"],
    })
    assert response.status_code == 302 and len(launched) == 1
    run = db_session.get(ForecastExperiment, launched[0])
    captured = run.result["events"]
    retire_event(event, planner_user.id)
    seen = {}
    def tuning_result(extract, periods, *, events, event_types):
        seen.update(events=events, event_types=event_types)
        result = sample_tuning_result()
        result["forecasts"][0]["events"] = [{
            "name": events[0]["name"], "event_type": events[0]["event_type"],
            "scope": events[0]["scope"], "scope_label": events[0]["scope_label"],
        }]
        return {**result, "events": list(events), "event_types": sorted(event_types)}
    monkeypatch.setattr("app.forecasting.experiments._tuning_result_for_extract", tuning_result)
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed" and run.result["events"] == captured
    assert seen == {"events": tuple(captured), "event_types": frozenset({"shutdown"})}
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}")
    assert page.status_code == 200 and b"Synthetic shutdown" in page.data
    assert b"Open the saved event snapshot" in page.data
    assert b"Retrospective calendar snapshot" not in page.data


def test_business_event_migration_round_trip():
    path = Path(__file__).parents[1] / "migrations" / "versions" / "c8a1e47b93d5_add_forecast_business_events.py"
    migration = runpy.run_path(str(path))
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
        with Operations.context(MigrationContext.configure(conn)):
            migration["upgrade"]()
            assert "forecast_business_events" in sa.inspect(conn).get_table_names()
            migration["downgrade"]()
            assert "forecast_business_events" not in sa.inspect(conn).get_table_names()


def test_shortlist_reuses_recipe_and_last_selection_across_extracts(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    from .test_rolling_model_tuning import configuration, history, rolling

    extract = saved_extract(db_session)
    key = "gradient_boosting_lag1#2"
    config = configuration(models=[key], model_labels={key: "Short horizon trees"}, retrain_every=13)
    result = rolling.run_evaluation(history(), extract.captured_at.date(), config)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning",
        requested_at=datetime.now(timezone.utc), finished_at=datetime.now(timezone.utc),
        status="completed", result={**result, "python": "test", "code_sha256": {}},
    )
    db_session.add(run)
    db_session.commit()
    endpoint = f"/ai-tools/experiments/runs/{run.id}/shortlist"
    data = {"action": "save", "model": key, "reason": "Check winter bias"}
    login(client, planner_user.email, "Planner!Pass1234")
    for invalid in ({"model": "combined"}, {"model": "sarimax"}, {"reason": " "}):
        assert client.post(endpoint, data={**data, **invalid}).status_code == 302
        db_session.refresh(run)
        assert not run.result.get("shortlist")
    response = client.post(endpoint, data=data, follow_redirects=True)
    assert b"Shortlisted: Check winter bias" in response.data
    db_session.refresh(run)
    assert run.result["settings"] == result["settings"]
    other = saved_extract(db_session)
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={other.id}&new=1").get_data(as_text=True)
    builder = json.loads(page.split('id="model-builder-data">')[1].split("</script>")[0])
    item, = builder["shortlist"]
    assert item["run_id"] == run.id and item["extract_id"] == extract.id
    assert item["recipe"] == config.search["boosting"]
    last = [row for row in result["selections"] if row["model"] == key][-1]
    fixed = configuration(models=[key], search={key: item["fixed"]})
    assert fixed.candidates(key) == [last["selected"]]
    remove = {"action": "remove", "model": key}
    assert client.post(endpoint, data=remove).status_code == 302
    db_session.refresh(run)
    assert not run.display_summary["shortlist"] and not run.result["shortlist"]
    with monkeypatch.context() as patch:
        patch.setitem(app.config, "APP_ENVIRONMENT", "production")
        assert client.post(endpoint, data=data).status_code == 403
    client.get("/auth/logout")
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.post(endpoint, data=data).status_code == 403


def test_rolling_form_preflights_before_queueing_and_saves_exact_settings(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    from app.forecasting.tuning_config import DEFAULT_SEARCH
    from scripts.rolling_model_tuning import run_evaluation
    from app.forecasting.tuning_config import RollingSettings
    from .test_weekly_model_tuning import history
    extract = saved_extract(db_session)
    extract.captured_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    db_session.commit()
    monkeypatch.setattr("app.forecasting.experiments._completed_weeks", lambda extract: history())
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    values = {
        "schema": "rolling-v1", "capture_identity": extract.capture_identity,
        "training_start": "2021-01-04", "tuning_start": "2023-01-02",
        "evaluation_start": "2024-01-01", "evaluation_end": "2025-12-28",
        "window": "fixed", "window_weeks": 104, "horizon": 4,
        "retrain_every": 4, "metric": "mae", "fit_budget": 3000,
        "models": ["regression"], "search": json.dumps(DEFAULT_SEARCH),
    }
    response = client.post(endpoint, data={**values, "fit_budget": 1})
    assert response.status_code == 400 and b"fit budget" in response.data
    assert b'value="fixed" selected' in response.data and b'value="mae" selected' in response.data
    assert not launched and ForecastExperiment.query.count() == 0
    response = client.post(endpoint, data={
        **values, "models": ["gradient_boosting_seasonal", "gradient_boosting_events"], "event_types": ["promotion"],
    })
    assert response.status_code == 400 and b"no recorded promotion" in response.data
    assert not launched and ForecastExperiment.query.count() == 0
    assert client.post(endpoint, data=values).status_code == 302 and len(launched) == 1
    run = db_session.get(ForecastExperiment, launched[0])
    assert run.result["schema"] == "rolling-v1"
    assert run.result["settings"]["window"] == "fixed"
    assert run.result["settings"]["search"] == DEFAULT_SEARCH
    seen = {}
    def result_for_extract(extract, settings, events, event_types, *, progress=None):
        seen.update(settings=settings, events=events, event_types=event_types)
        return {
            "kind": "tuning", "analysis_rules": "test", "python": "test",
            "scikit_learn": "test", "statsmodels": "test", "code_sha256": {},
            **run_evaluation(history(), extract.captured_at.date(), RollingSettings.parse(settings), events, event_types),
        }
    monkeypatch.setattr("app.forecasting.experiments._rolling_result_for_extract", result_for_extract)
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed", run.error
    assert seen["settings"] == run.result["settings"] and seen["event_types"] == frozenset()
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}")
    assert html.status_code == 200
    assert b"Paired WAPE differences vs same week last year" in html.data
    for text in (b"rolling evaluation", b"Same financial week last year", b"Recorded shutdown",
                 b"Parameter selection by evaluation year", b"Next development forecasts", b"2024",
                 b"4-week WAPE", b"Skill vs last year", b"Last year + recent growth",
                 b"Is there pattern left in the errors?", b"Total vs same weeks last year"):
        assert text in html.data
    content = html.get_data(as_text=True)
    prediction_table = re.search(
        r'<table[^>]*id="saved-origin-target-predictions".*?</table>', content, re.DOTALL,
    ).group(0)
    assert prediction_table.count("<tr>") == 101
    chart_data = json.loads(re.search(
        r'<script type="application/json" id="rolling-chart-data">(.*?)</script>', content,
        re.DOTALL,
    ).group(1))
    key = lambda row: (row["model"], row["variant"], row["origin"], row["lead"])
    assert sorted(({k: v for k, v in row.items() if k not in ("low", "high")} for row in chart_data["predictions"]),
                  key=key) == sorted(run.result["predictions"], key=key)
    assert any("low" in row for row in chart_data["predictions"])
    assert chart_data["scores"] == run.result["scores"]
    assert chart_data["horizon"] == 4
    assert chart_data["names"]["seasonal_naive"] == "Same financial week last year"
    assert "forecast_rolling_charts.js" in content
    prediction_count = len(run.result["predictions"])
    assert prediction_count > 100
    page_two = client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}&prediction_page=2",
    )
    assert page_two.status_code == 200 and b"Page 2 of" in page_two.data
    page_two_content = page_two.get_data(as_text=True)
    page_two_table = re.search(
        r'<table[^>]*id="saved-origin-target-predictions".*?</table>', page_two_content, re.DOTALL,
    ).group(0)
    assert page_two_table.count("<tr>") == min(100, prediction_count - 100) + 1
    assert client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}&prediction_page=0",
    ).status_code == 400
    assert client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}&prediction_page=999",
    ).status_code == 404
    client.get("/auth/logout")
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}").status_code == 200
    assert client.post(endpoint, data=values).status_code == 403


def test_research_runs_queue_respect_the_sealed_window_and_compare_against_live(
    app, db_session, client, planner_user, monkeypatch,
):
    from app.forecasting.tuning_config import DEFAULT_SEARCH, RollingSettings
    from .test_weekly_model_tuning import history
    extract = saved_extract(db_session)
    extract.captured_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    db_session.commit()
    monkeypatch.setattr("app.forecasting.experiments._completed_weeks", lambda extract: history())
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched, dispatched = [], []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    monkeypatch.setattr("app.forecasting.experiments.launch_experiment", lambda app, run_id: dispatched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    values = {
        "schema": "rolling-v1", "capture_identity": extract.capture_identity, "purpose": "explore",
        "training_start": "2021-01-04", "tuning_start": "2023-01-02",
        "evaluation_start": "2024-01-01", "evaluation_end": "2025-12-28",
        "window": "expanding", "window_weeks": 104, "horizon": 4, "retrain_every": 4, "tuning_retrain_every": 13,
        "metric": "mae", "fit_budget": 3000, "models": ["regression"], "search": json.dumps(DEFAULT_SEARCH),
    }

    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&new=1")
    assert b'data-sealed-start="2026-06-01" data-sealed-end="2026-11-29"' in page.data
    assert b'name="included_methods_present" value="1"' in page.data
    assert b'name="included_methods" value="gradient_boosting_live"' in page.data
    assert b'locked baseline' in page.data and b'Same week last year' in page.data
    leaking = client.post(endpoint, data={**values, "evaluation_end": "2026-06-07"})
    assert leaking.status_code == 400 and b"Exploratory evaluation must end by" in leaking.data
    estimate = client.post(f"{endpoint}/estimate", data=values)
    assert estimate.status_code == 200 and estimate.json["within_budget"] and estimate.json["fits"] > 0
    assert estimate.json["purpose"] == "explore" and len(estimate.json["folds"]) == 2
    assert ForecastExperiment.query.count() == 0
    assert client.post(f"{endpoint}/estimate", data={**values, "fit_budget": 1}).json["within_budget"] is False

    assert client.post(endpoint, data=values).status_code == 302 and len(launched) == 1
    first = launched[0]
    queued = client.post(endpoint, data={
        **values, "purpose": "confirm", "horizon": 12, "retrain_every": 1,
    }, follow_redirects=True)
    assert b"is queued (position 1)" in queued.data and len(launched) == 1
    confirm = ForecastExperiment.query.filter(ForecastExperiment.id != first).one()
    assert confirm.active_key is None and confirm.status == "queued"
    assert confirm.result["settings"]["evaluation_start"] == "2026-06-01"
    assert confirm.result["settings"]["evaluation_end"] == "2026-11-29"
    assert confirm.result["sealed_test"]["earlier_runs"] == []
    from app.forecasting.tuning_config import LIVE_SPECIFICATIONS
    parsed = RollingSettings.parse(confirm.result["settings"])
    assert parsed.candidates("sarimax")[0] == LIVE_SPECIFICATIONS["sarimax"]
    assert parsed.candidates("gradient_boosting_live")[0] == LIVE_SPECIFICATIONS["gradient_boosting_live"]
    client.post(endpoint, data=values)
    extra = ForecastExperiment.query.order_by(ForecastExperiment.id.desc()).first()
    assert b"Research queue" in client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}").data
    cancelled = client.post(f"/ai-tools/experiments/runs/{extra.id}/cancel", data={
        "reason": "Queued by mistake.",
    }, follow_redirects=True)
    db_session.expire_all()
    assert db_session.get(ForecastExperiment, extra.id).status == "cancelled"
    assert b"Cancellation reason: Queued by mistake." in cancelled.data
    with pytest.raises(ValidationError, match="already running"):
        start_experiment(extract.id, extract.capture_identity, planner_user.id, kind="comparison")
    db_session.rollback()

    _execute_experiment(app, first)
    db_session.expire_all()
    assert db_session.get(ForecastExperiment, first).status == "completed"
    assert dispatched == [confirm.id]
    assert db_session.get(ForecastExperiment, confirm.id).active_key == "active"
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={first}")
    assert b"Would changing the live forecast help?" in html.data
    assert b"Live champion" in html.data and b"Exploratory" in html.data

    _execute_experiment(app, confirm.id)
    db_session.refresh(confirm)
    assert confirm.status == "completed", confirm.error
    newer = saved_extract(db_session)
    newer.captured_at = extract.captured_at + timedelta(weeks=1)
    db_session.commit()
    weeks = history()
    last = weeks[-1]
    weeks.append(replace(last, start=last.start + timedelta(weeks=1), number=last.number + 1))
    monkeypatch.setattr("app.forecasting.experiments._completed_weeks", lambda extract: weeks)
    newer_page = f"/ai-tools/experiments/tuning?extract_id={newer.id}"
    page = client.get(newer_page)
    assert b"Overlapping evaluation ranges in the experiment log" in page.data
    assert f"extract_id={extract.id}&amp;run_id={confirm.id}".encode() in page.data

    response = client.post(f"/ai-tools/experiments/{newer.id}/tuning", data={
        **values, "capture_identity": newer.capture_identity, "purpose": "confirm", "horizon": 12,
        "retrain_every": 1,
    })
    assert response.status_code == 302 and len(launched) == 2
    repeated = db_session.get(ForecastExperiment, launched[-1])
    assert repeated.result["sealed_test"]["earlier_runs"] == [confirm.id]
    _execute_experiment(app, repeated.id)
    db_session.refresh(repeated)
    assert repeated.status == "completed", repeated.error
    page = client.get(f"{newer_page}&run_id={repeated.id}")
    assert f"Earlier runs {confirm.id} have overlapping evaluation ranges".encode() in page.data
    assert b"unbiased final check" not in page.data


def test_tuning_status_warns_about_a_quiet_run_without_failing_it(
    app, db_session, client, planner_user, monkeypatch,
):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 10, 5, tzinfo=tz)

    monkeypatch.setattr("app.forecasting.routes.datetime", FixedClock)
    monkeypatch.setitem(app.config, "APP_ENVIRONMENT", "production")
    extract = saved_extract(db_session)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning",
        requested_at=FixedClock.now(timezone.utc) - timedelta(minutes=10), status="running",
        active_key="active", display_summary={"progress": {
            "message": "Evaluating SARIMA", "completed": 1, "total": 3,
            "updated_at": "2026-12-01T10:00:00+00:00",
        }},
    )
    db_session.add(run)
    db_session.commit()
    status_url = f"/ai-tools/experiments/runs/{run.id}/status"
    assert client.get(status_url).status_code == 302
    login(client, planner_user.email, "Planner!Pass1234")
    status = client.get(status_url).json
    assert status["status"] == "running" and status["quiet"]
    assert status["message"] == "Evaluating SARIMA"
    assert db_session.get(ForecastExperiment, run.id).active_key == "active"

    run.status = "failed"
    run.active_key = None
    run.error = "Unable to fit any candidate."
    db_session.commit()
    assert client.get(status_url).json["status"] == "failed"
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").data
    assert b"Unable to fit any candidate." in page and b"Last step: Evaluating SARIMA" in page
    assert b'id="research-progress"' not in page


def test_running_experiment_cancels_at_checkpoint_and_keeps_reason(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    from app.auth.models import AuditLog
    from app.forecasting.experiments import claim_next_queued

    monkeypatch.setitem(app.config, "APP_ENVIRONMENT", "production")
    extract = saved_extract(db_session)
    extract.source_settings = {**extract.source_settings, "capture_environment": "production"}
    request_result = {"kind": "tuning", "schema": "rolling-v1", "settings": {},
                      "events": [], "event_types": [], "sealed_test": {"weeks": 26}}
    run, waiting = (
        ForecastExperiment(
            extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning",
            requested_at=datetime.now(timezone.utc), status="queued", result=request_result,
            active_key=active_key,
        ) for active_key in ("active", None)
    )
    db_session.add_all([run, waiting])
    db_session.commit()
    run_id, waiting_id, extract_id = run.id, waiting.id, extract.id
    endpoint = f"/ai-tools/experiments/runs/{run_id}/cancel"
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.post(endpoint, data={"reason": "Not permitted"}).status_code == 403
    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")

    def cancel_during_fit(*args, progress):
        response = client.post(endpoint, data={"reason": "  Recheck the selected models.  "}, follow_redirects=True)
        assert b"Cancellation requested" in response.data
        assert db_session.get(ForecastExperiment, run_id).status == "cancelling"
        assert claim_next_queued() is None
        progress("Starting another fit", 1, 2)
        pytest.fail("A cancelled worker must stop before another fit.")

    monkeypatch.setattr("app.forecasting.experiments._rolling_result_for_extract", cancel_during_fit)
    _execute_experiment(app, run_id)
    db_session.expire_all()
    cancelled = db_session.get(ForecastExperiment, run_id)
    assert cancelled.status == "cancelled" and cancelled.active_key is None and cancelled.finished_at is not None
    assert cancelled.result == request_result
    assert claim_next_queued() == waiting_id
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract_id}&run_id={run_id}")
    assert b"Cancellation reason: Recheck the selected models." in page.data
    assert client.get(f"/ai-tools/experiments/runs/{run_id}/status").json["status"] == "cancelled"
    audit = AuditLog.query.filter_by(action="forecast_experiment_cancel_requested").one()
    assert audit.user_id == planner_user.id and json.loads(audit.details)["reason"] == "Recheck the selected models."


def test_release_requires_confirmation_and_a_quiet_worker(
    app, db_session, client, planner_user, monkeypatch,
):
    from app.auth.models import AuditLog
    from app.forecasting.experiments import claim_next_queued

    monkeypatch.setitem(app.config, "APP_ENVIRONMENT", "production")
    extract = saved_extract(db_session)
    now = datetime.now(timezone.utc)
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning",
        requested_at=now - timedelta(minutes=10), status="running", active_key="active",
        display_summary={"progress": {"message": "Fitting", "updated_at": now.isoformat()}},
    )
    waiting = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning", requested_at=now, status="queued",
    )
    db_session.add_all([run, waiting])
    db_session.commit()
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/runs/{run.id}/cancel"
    release = {"release": "1", "worker_stopped": "1", "reason": "Development process stopped."}
    assert b"Release only a quiet run" in client.post(endpoint, data=release, follow_redirects=True).data
    db_session.refresh(run)
    run.display_summary = {"progress": {"message": "Fitting", "updated_at": (now - timedelta(minutes=6)).isoformat()}}
    db_session.commit()
    unconfirmed = client.post(endpoint, data={"release": "1"}, follow_redirects=True)
    assert b"Release only a quiet run" in unconfirmed.data
    assert db_session.get(ForecastExperiment, run.id).active_key == "active"
    released = client.post(endpoint, data=release, follow_redirects=True)
    assert b"Recovery reason: Development process stopped." in released.data
    db_session.refresh(run)
    assert run.status == "cancelled" and run.active_key is None
    assert claim_next_queued() == waiting.id
    audit = AuditLog.query.filter_by(action="forecast_experiment_released").one()
    assert audit.user_id == planner_user.id and json.loads(audit.details)["reason"] == release["reason"]


def test_releasing_a_run_without_a_milestone_hands_off_and_blocks_late_results(
    app, db_session, client, planner_user, monkeypatch,
):
    extract = saved_extract(db_session)
    now = datetime.now(timezone.utc)
    request_result = {"kind": "tuning"}
    run = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning", status="queued",
        active_key="active", requested_at=now - timedelta(minutes=6), result=request_result,
    )
    waiting = ForecastExperiment(
        extract_id=extract.id, extract_hash=extract.content_hash, kind="tuning", status="queued", requested_at=now,
    )
    db_session.add_all([run, waiting])
    db_session.commit()
    run_id, waiting_id, extract_id = run.id, waiting.id, extract.id
    login(client, planner_user.email, "Planner!Pass1234")
    launched = []
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    monkeypatch.setattr("app.forecasting.experiments.launch_experiment", lambda app, run_id: launched.append(run_id))

    def finish_after_release(*args, **kwargs):
        page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract_id}&run_id={run_id}")
        assert b'data-release-run>' in page.data
        outcome = client.post(f"/ai-tools/experiments/runs/{run_id}/cancel", data={
            "release": "1", "worker_stopped": "1",
        }, follow_redirects=True)
        assert b"The queue slot was manually released." in outcome.data
        assert launched == [waiting_id]
        return sample_tuning_result()

    monkeypatch.setattr("app.forecasting.experiments._tuning_result_for_extract", finish_after_release)
    _execute_experiment(app, run_id)
    db_session.expire_all()
    cancelled = db_session.get(ForecastExperiment, run_id)
    assert cancelled.status == "cancelled" and cancelled.active_key is None
    assert cancelled.result == request_result
    assert db_session.get(ForecastExperiment, waiting_id).active_key == "active"
    assert launched == [waiting_id]


def test_live_research_queues_for_separate_worker_without_issuing(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    from scripts import rolling_model_tuning

    from .test_rolling_model_tuning import configuration, history

    runner = app.test_cli_runner()
    assert runner.invoke(args=["forecast-research-worker", "--once"]).exit_code != 0
    monkeypatch.setitem(app.config, "APP_ENVIRONMENT", "production")
    monkeypatch.setattr("app.forecasting.experiments._completed_weeks", lambda extract: history())
    for module in ("routes", "experiments"):
        monkeypatch.setattr(f"app.forecasting.{module}.launch_experiment", lambda *_: pytest.fail("in-app fit"))
    extract = saved_extract(db_session)
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    page = f"/ai-tools/experiments/tuning?extract_id={extract.id}"
    settings = configuration().as_dict()
    values = {
        **settings, "schema": "rolling-v1", "capture_identity": extract.capture_identity,
        "search": json.dumps(settings["search"]),
    }
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.post(endpoint, data=values).status_code == 403
    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    assert b"research-form" not in client.get(f"{page}&new=1").data
    assert client.post(endpoint, data=values).status_code == 400
    assert client.post(f"{endpoint}/estimate", data=values).status_code == 400
    assert ForecastExperiment.query.count() == 0
    extract.source_settings = {**extract.source_settings, "capture_environment": "production"}
    db_session.commit()
    assert client.post(endpoint, data={"capture_identity": extract.capture_identity}).status_code == 403
    log = client.get(page).data
    log_menu = log.split(b'aria-label="Model research views">', 1)[1].split(b"</nav>", 1)[0]
    assert b'aria-current="page">Experiment log</a>' in log_menu
    assert b"New experiment" in log_menu and b"Live forecast" not in log_menu
    assert b'id="research-form"' not in log
    new_page = client.get(f"{page}&new=1").data
    assert b'aria-current="page">New experiment</span>' in new_page and b"Queue experiment" in new_page
    assert client.post(f"{endpoint}/estimate", data=values).json["within_budget"]
    for _ in range(2):
        assert client.post(endpoint, data=values, follow_redirects=True).status_code == 200
    first, second = ForecastExperiment.query.order_by(ForecastExperiment.id).all()
    assert first.active_key is second.active_key is None
    first_id, second_id = first.id, second.id
    status_url = f"/ai-tools/experiments/runs/{first_id}/status"
    waiting = client.get(status_url)
    assert waiting.json["status"] == "queued" and waiting.json["position"] == 1
    assert waiting.cache_control.no_store
    milestone_pages = []
    milestones = []
    predict = rolling_model_tuning._predictions

    def predict_with_progress(*args):
        if not milestone_pages:
            milestone_pages.append(client.get(f"{page}&run_id={first_id}").data)
            milestones.append(client.get(status_url).json)
        return predict(*args)

    monkeypatch.setattr(rolling_model_tuning, "_predictions", predict_with_progress)
    outcome = runner.invoke(args=["forecast-research-worker", "--once"])
    assert outcome.exit_code == 0, (outcome.output, outcome.exception)
    db_session.expire_all()
    first = db_session.get(ForecastExperiment, first_id)
    second = db_session.get(ForecastExperiment, second_id)
    assert first.status == "completed", first.error
    assert first.result["scores"] and first.result["sealed_test"]
    assert second.status == "queued" and second.active_key is None
    [milestone] = milestone_pages
    assert f"Run {first_id} is running".encode() in milestone
    assert b"Tuning " in milestone and b"candidate 1 of" in milestone
    assert b"evaluation blocks complete" in milestone and b'value="0" max=' in milestone
    assert status_url.encode() in milestone
    assert f'aria-current="page">Run {first_id}</span>'.encode() in milestone
    assert b'id="research-form"' not in milestone and b'id="experiment-log-title"' not in milestone
    [snapshot] = milestones
    assert snapshot["status"] == "running" and snapshot["position"] is None
    assert snapshot["completed"] == 0 < snapshot["total"] and snapshot["updated_at"] and not snapshot["quiet"]
    assert client.get(status_url).json["status"] == "completed"
    completed_page = client.get(f"{page}&run_id={first_id}").data
    assert b"Research forecasts (not issued)" in completed_page
    assert b"id=\"research-progress\"" not in completed_page
    assert client.post(f"/ai-tools/forecasts/cohort/issue/{first_id}").status_code == 403
    response = client.post(f"/ai-tools/experiments/runs/{first_id}/shortlist", data={
        "action": "save", "model": "regression", "reason": "Check another LIVE extract",
    }, follow_redirects=True)
    assert b"Shortlisted: Check another LIVE extract" in response.data
    assert b"Reuse shortlisted models in a new experiment" in response.data
    assert b"Research shortlist across extracts (1)" in client.get(f"{page}&new=1").data
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("app.forecasting.experiments._rolling_result_for_extract", interrupt)
    outcome = runner.invoke(args=["forecast-research-worker", "--once"])
    assert outcome.exit_code == 0, outcome.exception
    db_session.refresh(second)
    assert second.status == "failed" and second.active_key is None
    assert "worker stopped" in second.error
    assert ForecastIssuedPrediction.query.count() == 0


def test_customer_rolling_experiment_preflight_worker_and_saved_rendering(
    app, db_session, client, planner_user, monkeypatch,
):
    from .test_rolling_model_tuning import customer_configuration, customer_history

    extract = saved_extract(db_session)
    extract.captured_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = customer_history()
    extract.row_count = len(rows)
    for index, row in enumerate(rows):
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=index + 1, data=row, findings=[], has_findings=False,
        ))
    db_session.commit()
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    settings = customer_configuration().as_dict()
    values = {
        **settings, "search": json.dumps(settings["search"]),
        "schema": "rolling-v1", "capture_identity": extract.capture_identity,
    }
    response = client.post(endpoint, data=values)
    assert response.status_code == 400 and b"no captured customer IDs" in response.data
    assert not launched and ForecastExperiment.query.count() == 0
    assert b'value="gradient_boosting_seasonal" selected' in response.data
    extract.source_settings = {**extract.source_settings, "fields": [*REQUIRED_FIELDS, "customer_id"]}
    db_session.commit()
    values["capture_identity"] = extract.capture_identity
    assert client.post(endpoint, data=values).status_code == 302 and len(launched) == 1
    run = db_session.get(ForecastExperiment, launched[0])
    assert run.result["settings"]["segmentation_model"] == "gradient_boosting_seasonal"
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed", run.error
    assert run.result["code_sha256"]["customer_forecasting.py"]
    assert run.result["code_sha256"]["evaluation_diagnostics.py"]
    assert len(run.result["customer_forecasting"]["ranking"]["customers"]) == 5
    assert any(row["model"] == "customer_sum" for row in run.result["scores"])
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}")
    assert html.status_code == 200
    for text in (
        b"Customer forecasting: top five plus remainder", b"Top five + remainder (sum)",
        b"Baseline reconciliation", b"Saved customer origin-target predictions", b"The remainder includes unselected",
        b"customer:C5", b"Next forecast components",
    ):
        assert text in html.data


def test_new_experiment_defers_target_options_and_caches_them_per_capture(
    db_session, client, planner_user, viewer_user, monkeypatch,
):
    from app.forecasting.experiments import target_options

    first, second = saved_extract(db_session), saved_extract(db_session)
    for extract, customer in ((first, "FIRST"), (second, "SECOND")):
        extract.source_settings = {**extract.source_settings, "fields": ["customer_id", "customer_group"]}
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=1, data={"customer_id": customer, "customer_group": customer},
            findings=[], has_findings=False,
        ))
    db_session.commit()
    loaded = []

    def load(extract):
        loaded.append(extract.id)
        return target_options(extract)

    monkeypatch.setattr("app.forecasting.routes.target_options", load)
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.get(f"/ai-tools/experiments/{first.id}/tuning/targets").status_code == 403
    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    endpoint = "/ai-tools/experiments/tuning"
    first_url = f"{endpoint}?extract_id={first.id}"
    assert client.get(first_url).status_code == 200 and not loaded
    page = client.get(f"{first_url}&new=1")
    first_targets = f"/ai-tools/experiments/{first.id}/tuning/targets"
    assert first_targets.encode() in page.data and b'<option value="FIRST">' not in page.data
    assert not loaded
    for _ in range(2):
        assert client.get(first_targets).json == {
            "customers": [["FIRST", "FIRST - Name unavailable"]], "customer_group": [["FIRST", "FIRST"]],
        }
    assert client.get(f"/ai-tools/experiments/{second.id}/tuning/targets").json == {
        "customers": [["SECOND", "SECOND - Name unavailable"]], "customer_group": [["SECOND", "SECOND"]],
    }
    assert loaded == [first.id, second.id]


def test_scoped_experiment_with_review_periods_records_a_decision_and_can_be_revised(
    app, db_session, client, planner_user, viewer_user, monkeypatch,
):
    from app.auth.models import AuditLog
    from .test_rolling_model_tuning import configuration, customer_history

    extract = saved_extract(db_session)
    extract.captured_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    extract.source_settings = {**extract.source_settings, "fields": [*REQUIRED_FIELDS, "customer_id"]}
    rows = customer_history()
    extract.row_count = len(rows)
    for index, row in enumerate(rows):
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=index + 1, data=row, findings=[], has_findings=False,
        ))
    db_session.commit()
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&new=1").get_data(as_text=True)
    assert 'name="scope_customers"' in page and '<option value="C3">' not in page
    assert "not captured in this extract" in page  # Customer groups were not captured.
    settings = configuration(horizon=2, evaluation_end="2024-06-30").as_dict()
    values = {
        **settings, "search": json.dumps(settings["search"]), "schema": "rolling-v1",
        "capture_identity": extract.capture_identity, "name": "Key accounts", "question": "Are C1 and C2 predictable?",
        "scope": "customers", "scope_customers": ["C1", "C2"],
        "review_periods": "Spring, 03-01, 04-30\nJanuary 2024, 2024-01-01, 2024-01-31",
    }
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    response = client.post(endpoint, data={**values, "scope_customers": ["C1", "MISSING"]})
    assert response.status_code == 400 and b"Not present in this saved extract" in response.data
    assert b'<option value="C1" selected>' in response.data and not launched
    assert client.post(endpoint, data=values).status_code == 302 and len(launched) == 1
    run = db_session.get(ForecastExperiment, launched[0])
    assert run.result["settings"]["scope_keys"] == ["C1", "C2"]
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed", run.error
    assert run.result["target"]["keys"] == ["C1", "C2"]
    assert any("captured label" in warning for warning in run.result["warnings"])
    assert {item["label"] for item in run.result["review_periods"]} == {"Spring", "January 2024"}
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").get_data(as_text=True)
    for text in ("Key accounts &middot; does it beat the baseline?", "Are C1 and C2 predictable?",
                 "Selected customers weekly net GBP", "Review periods", "January 2024", "Experiment log",
                 "Record decision"):
        assert text in html, text

    decision = f"/ai-tools/experiments/runs/{run.id}/decision"
    assert client.post(decision, data={"decision": "keep", "finding": ""}).status_code == 302
    db_session.expire_all()
    assert "decision" not in db_session.get(ForecastExperiment, run.id).result
    response = client.post(decision, data={
        "decision": "investigate", "finding": "Better at lead 1 only.", "next_action": "Try seasonal boosting.",
    })
    assert response.status_code == 302
    client.post(decision, data={"decision": "reject", "finding": "Worse than baseline overall."})
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.result["decision"]["decision"] == "reject"
    assert [item["decision"] for item in run.result["decision_history"]] == ["investigate", "reject"]
    assert run.display_summary["decision"]["decision"] == "reject"
    assert AuditLog.query.filter_by(action="forecast_experiment_decision").count() == 2
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").get_data(as_text=True)
    assert "Worse than baseline overall." in html and "Earlier decisions (1)" in html

    revise = client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}&copy_from={run.id}",
    ).get_data(as_text=True)
    assert 'value="Key accounts (revised)"' in revise and "Settings copied from run" in revise
    assert '<option value="C2" selected>' in revise and "Spring, 03-01, 04-30" in revise

    client.get("/auth/logout")
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert client.post(decision, data={"decision": "keep", "finding": "x"}).status_code == 403


def test_clean_workflow_runs_and_revises_customer_and_group_total_comparisons(
    app, db_session, client, planner_user, monkeypatch,
):
    from .test_rolling_model_tuning import aggregate_configuration, grouped_history

    extract = saved_extract(db_session)
    extract.captured_at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    rows = grouped_history()
    extract.row_count = len(rows)
    extract.source_settings = {**extract.source_settings, "fields": [*REQUIRED_FIELDS, "customer_id"]}
    for index, row in enumerate(rows):
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=index + 1, data=row, findings=[], has_findings=False,
        ))
    db_session.commit()
    monkeypatch.setattr("app.forecasting.routes.dependencies_available", lambda: True)
    launched = []
    monkeypatch.setattr("app.forecasting.routes.launch_experiment", lambda app, run_id: launched.append(run_id))
    login(client, planner_user.email, "Planner!Pass1234")
    page = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&new=1").get_data(as_text=True)
    step_titles = ("1. Purpose", "2. Models", "3. Inputs", "4. Evaluation design",
                   "5. Advanced modelling", "6. Check and run")
    headings = re.findall(r'<(?:h3|summary) class="card-header h5 mb-0"[^>]*>(\d\. [^<]+)', page)
    assert tuple(heading.strip() for heading in headings) == step_titles
    assert 'id="advanced-modelling" class="card mb-3" data-targets-url=' in page
    panel_pattern = r'<details class="border rounded mb-3"( open)?(?: data-needs-targets)?>\s*<summary[^>]*>([^\n<]+)'
    advanced = page.split('id="advanced-modelling"', 1)[1].split('id="experiment-run"', 1)[0]
    assert re.findall(panel_pattern, advanced) == [
        ("", "Forecast target"), ("", "Build the company total from parts"), ("", "Split out specific customers"),
        ("", "Planned growth scenario"), ("", "Tuning metric"),
    ]
    assert 'value="12" required' in page
    assert '<input type="hidden" name="models" value="sarimax">' in page
    assert '<input type="hidden" name="models" value="gradient_boosting_lag1#1">' in page
    assert 'id="core-models"' in page and 'id="config-rows"' in page and 'id="add-model-type"' in page
    assert 'id="model-builder-data"' in page and 'name="model_labels"' in page and "JSON lists" not in page
    builder_js = (Path(app.root_path) / "static" / "js" / "modules" / "forecast_model_builder.js").read_text(encoding="utf-8")
    assert "Lag 1 uses the latest weekly value" in builder_js and "Winter, 12-01, 02-29" in page
    assert 'id="customer_limit" name="customer_limit" min="0" max="100" value="10"' in page
    settings = aggregate_configuration().as_dict()
    values = {
        **settings, "schema": "rolling-v1", "capture_identity": extract.capture_identity,
        "search": json.dumps(settings["search"]), "review_periods": "Winter, 12-01, 02-29\nSpring, 03-01, 05-31",
        "aggregation_controls": "1", "name": "Build the total", "question": "Does aggregation beat lag one?",
    }
    endpoint = f"/ai-tools/experiments/{extract.id}/tuning"
    response = client.post(endpoint, data=values)
    assert response.status_code == 400 and b"no captured Epicor customer groups" in response.data
    assert not launched
    extract.source_settings = {**extract.source_settings, "fields": [*REQUIRED_FIELDS, "customer_id", "customer_group"]}
    db_session.commit()
    values["capture_identity"] = extract.capture_identity
    assert client.post(endpoint, data=values).status_code == 302
    run = db_session.get(ForecastExperiment, launched[0])
    assert run.result["settings"]["aggregation_levels"] == ["customers", "customer_group"]
    _execute_experiment(app, run.id)
    db_session.expire_all()
    run = db_session.get(ForecastExperiment, run.id)
    assert run.status == "completed", run.error
    assert run.result["group_forecasting"] and run.result["customer_forecasting"]
    html = client.get(f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}").get_data(as_text=True)
    for text in ("Most accurate method", "Customer-group total", "all prior-known customers", "all prior-known groups",
                 "rolling-period", "Detailed scores:", "configured defaults", "Decision and learning"):
        assert text in html, text
    chart = json.loads(re.search(r'id="rolling-chart-data">(.*?)</script>', html, re.DOTALL).group(1))
    assert chart["review_periods"] == run.result["review_periods"]
    assert any(row["group"] == "Review: Winter / Lead 12" for row in chart["scores"])
    revised = client.get(
        f"/ai-tools/experiments/tuning?extract_id={extract.id}&run_id={run.id}&copy_from={run.id}",
    ).get_data(as_text=True)
    assert 'id="advanced-modelling" class="card mb-3" open data-targets-url=' in revised
    revised_panels = re.findall(panel_pattern, revised)
    assert (" open", "Build the company total from parts") in revised_panels
    assert ("", "Forecast target") in revised_panels
    assert 'name="aggregation_levels" value="customer_group" checked' in revised
    assert 'name="aggregation_levels" value="customers" checked' in revised
    assert 'id="customer_limit" name="customer_limit" min="0" max="100" value="0"' in revised
    # No aggregation checkboxes means the component-model selector is intentionally unused.
    assert client.post(endpoint, data={**values, "aggregation_levels": []}).status_code == 302
    next_run = db_session.get(ForecastExperiment, launched[-1])
    assert next_run.result["settings"]["aggregation_levels"] == []
    assert next_run.result["settings"]["segmentation_model"] == ""

def test_recorded_shutdown_weeks_without_releases_become_zero_intake_only_when_unobserved():
    from datetime import date
    from decimal import Decimal

    from app.forecasting.customer_forecasting import _same_observation
    from app.forecasting.experiments import zero_shutdown_weeks
    from app.forecasting.weekly_intake import IntakeWeek

    def week(start, **values):
        return IntakeWeek(number=52, start=start, partial=False, possible_shutdown=False, **values)

    closed = week(date(2025, 12, 29))
    traded = week(date(2025, 12, 22), releases=3, net_gbp=Decimal(5))
    excluded = week(date(2025, 12, 15), releases=1, exceptions=1)
    outside = week(date(2025, 6, 2))
    events = (
        {"event_type": "shutdown", "scope": "all", "start": "2025-12-15", "end": "2026-01-01"},
        {"event_type": "shutdown", "scope": "customer", "start": "2025-06-01", "end": "2025-06-08"},
        {"event_type": "promotion", "scope": "all", "start": "2025-06-01", "end": "2025-06-08"},
    )

    weeks, filled = zero_shutdown_weeks([excluded, traded, closed, outside], events)

    assert filled == ["2025-12-29"]
    assert [item.net_gbp for item in weeks] == [None, Decimal(5), Decimal(0), None]
    assert _same_observation(closed, weeks[2])
    assert not _same_observation(excluded, week(excluded.start, releases=1, exceptions=1, net_gbp=Decimal(0)))
