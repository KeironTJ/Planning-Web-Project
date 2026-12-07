from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.forecasting.forecast_monitoring import _paired_wape_interval
from app.forecasting.models import (
    ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction,
)
from app.forecasting.weekly_intake import REQUIRED_FIELDS, financial_year_start
from .conftest import login


def test_paired_wape_interval_is_deterministic_and_uses_shared_weeks_only():
    start = financial_year_start(2027)
    end = financial_year_start(2028)
    first_week = start
    last_week = end - timedelta(weeks=1)
    weeks = (last_week - first_week).days // 7 + 1
    combined = {}
    benchmark = {}
    for offset in range(weeks):
        target = first_week + timedelta(weeks=offset)
        actual = Decimal(1000 + offset * 10)
        combined[target] = (actual + Decimal(30 + offset % 5), actual, 7)
        benchmark[target] = (actual + Decimal(100 + offset % 7), actual, 7)
    benchmark[end] = (Decimal("1200"), Decimal("1100"), 7)
    methods = {
        "Combined": combined,
        "same-week-last-year": benchmark,
    }

    interval = _paired_wape_interval(methods)
    assert interval == _paired_wape_interval(methods)
    assert interval["paired_weeks"] == weeks
    assert interval["issue_lead_days"] == 7
    assert interval["resamples"] == 2000
    assert interval["ci_high"] < 0


def test_paired_wape_interval_rejects_different_issue_leads():
    start = financial_year_start(2027)
    end = financial_year_start(2028)
    weeks = (end - start).days // 7
    combined = {}
    benchmark = {}
    for offset in range(weeks):
        target = start + timedelta(weeks=offset)
        actual = Decimal("1000")
        combined[target] = (actual + Decimal("50"), actual, 7)
        benchmark[target] = (actual + Decimal("100"), actual, 14)

    interval = _paired_wape_interval({
        "Combined": combined,
        "same-week-last-year": benchmark,
    })

    assert interval["paired_weeks"] == 0
    assert interval["lead_mismatch_weeks"] == weeks
    assert interval["ci_low"] is None
    assert "different leads" in interval["reason"]


def test_paired_wape_interval_rejects_mixed_lead_across_cohort():
    start = financial_year_start(2027)
    end = financial_year_start(2028)
    weeks = (end - start).days // 7
    combined = {}
    benchmark = {}
    for offset in range(weeks):
        target = start + timedelta(weeks=offset)
        actual = Decimal("1000")
        lead_days = 7 if offset else 14
        combined[target] = (actual + Decimal("50"), actual, lead_days)
        benchmark[target] = (actual + Decimal("100"), actual, lead_days)

    interval = _paired_wape_interval({
        "Combined": combined,
        "same-week-last-year": benchmark,
    })

    assert interval["paired_weeks"] == weeks
    assert interval["ci_low"] is None
    assert "one fixed issue lead" in interval["reason"]


def test_paired_wape_interval_waits_for_full_financial_year():
    start = financial_year_start(2027)
    end = financial_year_start(2028)
    first_week = start
    last_week = end - timedelta(weeks=1)
    weeks = (last_week - first_week).days // 7 + 1
    combined = {}
    benchmark = {}
    for offset in range(1, weeks + 1):
        target = first_week + timedelta(weeks=offset)
        actual = Decimal("1000")
        combined[target] = (actual + Decimal("50"), actual, 7)
        benchmark[target] = (actual + Decimal("100"), actual, 7)

    interval = _paired_wape_interval({
        "Combined": combined,
        "same-week-last-year": benchmark,
    })

    assert interval["paired_weeks"] == weeks
    assert interval["ci_low"] is None
    assert "full financial year" in interval["reason"]


def actual_extract(db_session):
    extract = ForecastDataExtract(
        captured_at=datetime(2027, 1, 25, tzinfo=timezone.utc), source="bskyVA05v1",
        rules_version="test", row_count=0, content_hash="c" * 64,
        source_settings={"capture_environment": "testing", "fields": list(REQUIRED_FIELDS)},
        summary={"rules": {}, "counts": {}, "flagged_rows": 0},
    )
    db_session.add(extract)
    db_session.flush()
    rows = [
        (1, "2027-01-04", "100000"),
        (2, "2027-01-11", "200000"),
        (3, "2027-01-18", "150000"),
        (4, "2027-01-18", None),
    ]
    for source_row_id, order_date, amount in rows:
        db_session.add(ForecastDataRecord(
            extract_id=extract.id,
            source_row_id=source_row_id,
            data={
                "order_num": source_row_id,
                "order_line": 1,
                "rel_num": 1,
                "assembly_seq": 0,
                "order_date": order_date,
                "release_price_gbp": amount,
                "void_line": False,
            },
            findings=[],
            has_findings=False,
        ))
    extract.row_count = len(rows)
    db_session.commit()
    return extract


def add_issue(db_session, *, method, target, amount, issued_at, source_id=1):
    db_session.add(ForecastIssuedPrediction(
        extract_id=source_id,
        extract_hash=f"{source_id:064d}"[-64:],
        method=method,
        target_week_start=date.fromisoformat(target),
        forecast_gbp=Decimal(amount),
        issued_at=datetime.fromisoformat(issued_at).replace(tzinfo=timezone.utc),
    ))


def test_monitoring_uses_latest_issue_and_scores_only_usable_complete_actuals(
    db_session, client, viewer_user,
):
    extract = actual_extract(db_session)
    add_issue(
        db_session, method="Combined", target="2027-01-04", amount="90000",
        issued_at="2026-12-05T12:00:00",
    )
    add_issue(
        db_session, method="Combined", target="2027-01-04", amount="110000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="Combined", target="2027-01-11", amount="220000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="Baseline", target="2027-01-04", amount="120000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="same-week-last-year", target="2027-01-04", amount="105000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="Flagged", target="2027-01-18", amount="100000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="Partial", target="2027-01-25", amount="100000",
        issued_at="2026-12-06T12:00:00",
    )
    add_issue(
        db_session, method="Not present", target="2027-02-01", amount="100000",
        issued_at="2026-12-06T12:00:00",
    )
    db_session.commit()

    login(client, viewer_user.email, "Viewer!Pass1234")
    response = client.get(
        f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}",
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "10.00%" in html
    assert "20.00%" in html
    assert "15,000.00" in html
    assert "Quality-flagged week; excluded from scores" in html
    assert "Target week is incomplete at extract capture" in html
    assert "No actual week in selected extract" in html
    assert "Paired prospective comparison" in html
    assert "requires at least 52 paired eligible target weeks" in html
    assert "Lead days" in html
    assert '<td class="text-end">29</td>' in html
    assert "90,000.00" not in html
    assert extract.content_hash in html


def test_monitoring_does_not_score_extract_without_required_gbp_fields(
    db_session, client, viewer_user,
):
    extract = actual_extract(db_session)
    extract.source_settings = {"capture_environment": "testing", "fields": []}
    db_session.add(ForecastIssuedPrediction(
        extract_id=extract.id, extract_hash=extract.content_hash, method="Candidate",
        target_week_start=date(2027, 1, 4), forecast_gbp=Decimal("100"),
        issued_at=datetime(2026, 12, 6, tzinfo=timezone.utc),
    ))
    db_session.commit()
    login(client, viewer_user.email, "Viewer!Pass1234")
    html = client.get(
        f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}",
    ).get_data(as_text=True)
    assert "required weekly GBP fields" in html
    assert "Required GBP fields missing from actual extract" in html
    assert "Scored weeks</th>" in html
    assert "<td class=\"text-end\">0</td>" in html
