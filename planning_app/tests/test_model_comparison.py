from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.auth.models import AuditLog
from app.core.exceptions import ValidationError
from app.forecasting import auto_issue
from app.forecasting import model_comparison as mc
from app.forecasting.models import ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction
from app.forecasting.weekly_intake import REQUIRED_FIELDS, financial_year_start
from app.sales.orders.models import ImportBatch
from .conftest import login

FIRST = financial_year_start(2023)
WEEKS = 140
SHUTDOWN = FIRST + timedelta(weeks=130)
FLAGGED = FIRST + timedelta(weeks=135)
CAPTURED = datetime.combine(FIRST + timedelta(weeks=WEEKS), datetime.min.time(), timezone.utc)
EVENTS = [{"event_type": "shutdown", "scope": "all", "start": SHUTDOWN.isoformat(),
           "end": (SHUTDOWN + timedelta(days=4)).isoformat()}]


def make_extract(db_session, hash_char="a"):
    extract = ForecastDataExtract(
        captured_at=CAPTURED, source="bskyVA05v1", rules_version="test", row_count=0,
        content_hash=hash_char * 64,
        source_settings={"capture_environment": "testing", "fields": list(REQUIRED_FIELDS)},
        summary={"rules": {}, "counts": {}, "flagged_rows": 0},
    )
    db_session.add(extract)
    db_session.flush()
    rows = [
        (FIRST + timedelta(weeks=offset), str(100000 + 20000 * ((offset % 52) // 13) + 500 * offset))
        for offset in range(WEEKS) if FIRST + timedelta(weeks=offset) != SHUTDOWN
    ] + [(FLAGGED, None)]
    for row_id, (order_date, amount) in enumerate(rows, start=1):
        db_session.add(ForecastDataRecord(
            extract_id=extract.id, source_row_id=row_id, findings=[], has_findings=False,
            data={"order_num": row_id, "order_line": 1, "rel_num": 1, "assembly_seq": 0,
                  "order_date": order_date.isoformat(), "release_price_gbp": amount, "void_line": False},
        ))
    extract.row_count = len(rows)
    db_session.commit()
    return extract


class Clock(datetime):
    issued_on = CAPTURED + timedelta(days=2)

    @classmethod
    def now(cls, tz=None):
        return cls.issued_on


@pytest.fixture
def fast_sarima(monkeypatch):
    monkeypatch.setattr(mc, "datetime", Clock)
    monkeypatch.setitem(mc.FORECASTERS, "sarima", lambda history, filled, targets: [filled[-1]] * len(targets))
    monkeypatch.setitem(mc.FORECASTERS, "sarima_promo", lambda history, filled, targets: [filled[-1]] * len(targets))
    mc._CACHE.clear()
    yield
    mc._CACHE.clear()


def test_series_counts_recorded_shutdowns_as_zero_and_leaves_flagged_weeks_unscored(db_session):
    series = {week.start: week for week in mc.weekly_series(make_extract(db_session), EVENTS)}

    assert len(series) == WEEKS
    assert (series[SHUTDOWN].actual, series[SHUTDOWN].shutdown) == (0.0, True)
    assert series[FLAGGED].actual is None
    assert series[FIRST].actual == 100000.0


def test_gaps_are_interpolated_and_scores_skip_zero_actuals_for_percentages():
    weeks = [mc.Week(FIRST + timedelta(weeks=i), value, False) for i, value in enumerate([10.0, None, 30.0])]
    assert mc._filled(weeks) == [10.0, 20.0, 30.0]

    result = mc.scores([(105.0, 100.0), (130.0, 100.0), (5.0, 0.0), (None, 50.0)])

    assert (result["weeks"], result["band_weeks"], result["within"]) == (3, 2, 1)
    assert result["mae"] == pytest.approx(40 / 3)
    assert result["wape"] == pytest.approx(20.0)
    assert result["bias"] == pytest.approx(40 / 3)
    assert result["mape"] == pytest.approx(17.5)


def test_compare_reports_skill_relative_to_same_week_last_year(db_session):
    comparison = mc.compare(make_extract(db_session), EVENTS)
    baseline_mae = comparison["results"]["last_year"]["scores"]["mae"]

    assert comparison["results"]["last_year"]["scores"]["skill"] == pytest.approx(0.0)
    for key, result in comparison["results"].items():
        assert result["scores"]["skill"] == pytest.approx(
            100 * (baseline_mae - result["scores"]["mae"]) / baseline_mae,
        )


def test_promotion_weeks_are_flagged_and_only_the_promotion_variant_learns_the_uplift():
    promo = {"event_type": "promotion", "scope": "customer", "start": FIRST.isoformat(),
             "end": (FIRST + timedelta(days=2)).isoformat()}
    assert mc._week(FIRST, 1.0, [promo]).promotion and not mc._week(FIRST + timedelta(weeks=1), 1.0, [promo]).promotion

    weeks = [mc.Week(FIRST + timedelta(weeks=i), 100.0 + (500.0 if i % 7 == 0 else 0.0), False, i % 7 == 0)
             for i in range(160)]
    history, targets = weeks[:-12], [mc.Week(w.start, None, False, w.promotion) for w in weeks[-12:]]
    filled = mc._filled(history)
    plain = mc.forecast_boosting(history, filled, targets)
    with_promo = mc.FORECASTERS["boosting_promo"](history, filled, targets)

    promoted = [index for index, week in enumerate(targets) if week.promotion]
    assert promoted
    for index in promoted:
        assert with_promo[index] > 500 > plain[index]


def test_compare_scores_every_model_on_the_last_twelve_completed_weeks(db_session):
    comparison = mc.compare(make_extract(db_session), EVENTS)

    assert len(comparison["test"]) == mc.HORIZON
    assert comparison["history"][-1].start + timedelta(weeks=1) == comparison["test"][0].start
    for key, result in comparison["results"].items():
        assert result["error"] is None, key
        assert result["scores"]["weeks"] == mc.HORIZON - 1  # flagged week is not scored
        test_shutdown = [value for week, value in zip(comparison["test"], result["values"]) if week.shutdown]
        assert test_shutdown == [0.0]


def test_block_wape_scores_complete_four_week_totals_and_range_uses_held_out_weeks():
    test = [mc.Week(FIRST + timedelta(weeks=i), 100.0, i == 2) for i in range(8)]
    test[5].actual = None
    values = [110.0, 90.0, 0.0, 120.0] + [100.0] * 4

    # First block: |320 - 400| / 400; second block skipped for its unusable week.
    assert mc.block_wape(values, test) == pytest.approx(20.0)

    errors_only = [mc.Week(FIRST + timedelta(weeks=i), 100.0, False) for i in range(5)]
    result = mc.likely_range([110.0, 120.0, 130.0, 140.0, 150.0], errors_only)
    # 80th percentile of 10..50 is 40; the largest error is outside a range built from the other four.
    assert result == {"half_width": 40.0, "hits": 4, "weeks": 5}
    assert mc.likely_range([110.0, None], errors_only[:2]) is None


def test_comparison_is_shared_with_other_workers(app, db_session, fast_sarima, monkeypatch):
    extract = make_extract(db_session)
    with app.test_request_context():
        computed = mc.cached_compare(extract)
        mc._CACHE.clear()  # another gunicorn worker has an empty in-process cache
        monkeypatch.setattr(mc, "compare", Mock(side_effect=AssertionError("recomputed")))

        shared = mc.cached_compare(extract, run=False)

    assert shared is not None
    assert shared["results"]["last_year"]["values"] == computed["results"]["last_year"]["values"]


def test_issue_saves_twelve_weeks_from_next_monday_once_per_extract(db_session, fast_sarima, planner_user):
    extract = make_extract(db_session)

    entries = mc.issue(extract, planner_user.id, EVENTS)

    weeks = sorted({entry.target_week_start for entry in entries})
    assert len(weeks) == mc.HORIZON and len(entries) == len(mc.MODELS) * mc.HORIZON
    assert weeks[0] == CAPTURED.date() + timedelta(weeks=1)
    assert {entry.cohort for entry in entries} == {mc.COHORT}
    assert "holdout" in AuditLog.query.filter_by(action="forecast_weekly_issued").one().details
    with pytest.raises(ValidationError, match="already issued"):
        mc.issue(extract, planner_user.id, EVENTS)


def test_monday_issue_starts_with_the_current_week(db_session, fast_sarima, planner_user, monkeypatch):
    monkeypatch.setattr(Clock, "issued_on", CAPTURED + timedelta(hours=7))
    extract = make_extract(db_session)

    entries = mc.issue(extract, planner_user.id, EVENTS)

    weeks = sorted({entry.target_week_start for entry in entries})
    assert weeks[0] == CAPTURED.date() and len(weeks) == mc.HORIZON


def test_forecast_page_compares_issues_and_feeds_monitoring(
    db_session, client, planner_user, fast_sarima,
):
    extract = make_extract(db_session)
    login(client, planner_user.email, "Planner!Pass1234")

    assert "Compare models" in client.get("/ai-tools/forecast").get_data(as_text=True)
    response = client.get("/ai-tools/forecast?run=1", follow_redirects=True)
    html = response.get_data(as_text=True)
    assert response.request.path == "/ai-tools/forecast"
    assert "Lowest MAE" in html and "Gradient boosting" in html and "Issue forecast" in html
    assert "WAPE" in html and "Bias GBP" in html and "Skill vs baseline" in html
    assert "Most accurate model" in html and "4-week WAPE" in html
    assert "Weekly error by model" in html and "Data, settings and events" in html
    assert "How to read the scores" in html
    assert "4-week totals and relative error" in html and "Relative weekly error" in html

    response = client.post("/ai-tools/forecast/issue", data={"extract_id": extract.id}, follow_redirects=True)

    assert "Forecast issued" in response.get_data(as_text=True)
    issued_html = client.get("/ai-tools/forecast").get_data(as_text=True)
    assert "Forecast range (80%)" in issued_html
    assert "not a guarantee" not in issued_html
    assert ForecastIssuedPrediction.query.filter_by(cohort=mc.COHORT).count() == len(mc.MODELS) * mc.HORIZON
    monitoring = client.get(f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}")
    assert f"Cohort {mc.COHORT}" in monitoring.get_data(as_text=True)


def test_forecast_issue_requires_manage_permission_and_runs_in_production(
    app, db_session, client, planner_user, viewer_user, monkeypatch, fast_sarima,
):
    extract = make_extract(db_session)
    login(client, viewer_user.email, "Viewer!Pass1234")
    assert "A planning manager issues the forecast" in client.get("/ai-tools/forecast").get_data(as_text=True)
    assert client.post("/ai-tools/forecast/issue", data={"extract_id": extract.id}).status_code == 403

    client.get("/auth/logout")
    login(client, planner_user.email, "Planner!Pass1234")
    monkeypatch.setitem(app.config, "APP_ENVIRONMENT", "production")
    assert "Compare models" in client.get("/ai-tools/forecast").get_data(as_text=True)
    response = client.post("/ai-tools/forecast/issue", data={"extract_id": extract.id}, follow_redirects=True)
    assert "Forecast issued" in response.get_data(as_text=True)
    assert ForecastIssuedPrediction.query.count() == len(mc.MODELS) * mc.HORIZON


def _sales_batches(db_session, uploaded_at, types=auto_issue.SALES_IMPORTS):
    for import_type in types:
        db_session.add(ImportBatch(import_type=import_type, status=ImportBatch.STATUS_SUCCESS, uploaded_at=uploaded_at))
    db_session.commit()


def test_auto_issue_waits_for_monday_hour_and_todays_sales_import_then_claims_once(app, db_session, monkeypatch):
    started = []
    monkeypatch.setattr(auto_issue.threading, "Thread", lambda **kwargs: Mock(start=lambda: started.append(kwargs)))
    monkeypatch.setitem(app.config, "FORECAST_AUTO_ISSUE", True)
    monkeypatch.setitem(app.config, "FORECAST_AUTO_ISSUE_HOUR", 6)
    monday = datetime(2026, 12, 14, 7, tzinfo=timezone.utc)

    _sales_batches(db_session, monday - timedelta(days=1))
    _sales_batches(db_session, monday.replace(hour=1), types=("epicor_sales_open",))
    assert not auto_issue.run_if_due(app, monday.replace(hour=5))
    assert not auto_issue.run_if_due(app, monday + timedelta(days=1))
    assert not auto_issue.run_if_due(app, monday)  # closed-order import not refreshed today

    _sales_batches(db_session, monday.replace(hour=2), types=("epicor_sales_closed",))
    assert auto_issue.run_if_due(app, monday)
    assert not auto_issue.run_if_due(app, monday + timedelta(minutes=1))
    assert [call["args"][1] for call in started] == [monday.date()]

    monkeypatch.setitem(app.config, "FORECAST_AUTO_ISSUE", False)
    assert not auto_issue.run_if_due(app, monday + timedelta(weeks=1))


def test_auto_issue_saves_todays_extract_issues_once_and_records_status(app, db_session, fast_sarima, monkeypatch):
    extract = make_extract(db_session)
    periods = []

    def save(user_id, period):
        periods.append((user_id, period))
        return extract

    monkeypatch.setattr("app.forecasting.data_quality.save_va05_extract", save)
    day = Clock.issued_on.date()

    auto_issue._run(app, day)

    assert periods == [(None, (auto_issue.DATA_START, day))]
    assert ForecastIssuedPrediction.query.filter_by(cohort=mc.COHORT, issued_by_id=None).count() == (
        len(mc.MODELS) * mc.HORIZON
    )
    assert f"Issued {len(mc.MODELS) * mc.HORIZON}" in auto_issue.last_status()
    auto_issue._run(app, day)
    assert len(periods) == 1 and "already issued today" in auto_issue.last_status()

    monkeypatch.setattr(mc, "issue", Mock(side_effect=ValidationError("No usable weeks to fit.")))
    auto_issue._run(app, day + timedelta(weeks=1))
    assert "Failed: No usable weeks to fit." in auto_issue.last_status()
