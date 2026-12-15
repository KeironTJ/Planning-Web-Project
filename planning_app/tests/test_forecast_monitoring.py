from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.forecasting.forecast_monitoring import (
    _paired_wape_interval, build_forecast_monitoring, monitoring_focus,
)
from app.forecasting.models import (
    ForecastBusinessEvent, ForecastDataExtract, ForecastDataRecord, ForecastIssuedPrediction,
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


def paired_year(skip=(), extra_weeks=0, candidate_error=None, benchmark_error=None):
    start = financial_year_start(2027)
    weeks = (financial_year_start(2028) - start).days // 7 + extra_weeks
    combined, benchmark = {}, {}
    for offset in range(weeks):
        if offset in skip:
            continue
        target = start + timedelta(weeks=offset)
        actual = Decimal("1000")
        combined[target] = (actual + (candidate_error or (lambda _: Decimal("50")))(offset), actual, 7)
        benchmark[target] = (actual + (benchmark_error or (lambda _: Decimal("-150")))(offset), actual, 7)
    return {"Combined": combined, "same-week-last-year": benchmark}


def test_paired_wape_interval_allows_a_missing_week_inside_the_financial_year():
    methods = paired_year(skip={20}, extra_weeks=2)

    interval = _paired_wape_interval(methods)

    assert interval["paired_weeks"] == len(methods["Combined"])
    assert interval["ci_high"] < 0
    assert interval["acceptance"] == {"wape": True, "bias": True, "within_band": True, "passed": True}
    assert interval["candidate"]["within_band_percent"] == 100
    assert interval["benchmark"]["under_band"] == interval["paired_weeks"]


def test_paired_wape_interval_weights_edge_weeks_like_any_other_week():
    # Combined is worse only in the first and last weeks; unwrapped blocks rarely drew them.
    last = (financial_year_start(2028) - financial_year_start(2027)).days // 7 - 1
    methods = paired_year(candidate_error=lambda offset: Decimal("900" if offset in (0, last) else "50"),
                          benchmark_error=lambda _: Decimal("80"))

    interval = _paired_wape_interval(methods)

    assert interval["ci_low"] <= interval["difference"] <= interval["ci_high"]
    assert interval["acceptance"]["passed"] is False


def test_paired_wape_acceptance_requires_the_within_band_floor():
    methods = paired_year(candidate_error=lambda offset: Decimal("90" if offset % 3 else "150"),
                          benchmark_error=lambda _: Decimal("400"))

    interval = _paired_wape_interval(methods)

    assert interval["ci_high"] < 0
    assert interval["candidate"]["within_band_percent"] > 60
    assert interval["acceptance"]["passed"] is True
    methods = paired_year(candidate_error=lambda offset: Decimal("120" if offset % 3 else "90"),
                          benchmark_error=lambda _: Decimal("400"))
    interval = _paired_wape_interval(methods)
    assert interval["candidate"]["within_band_percent"] < 35
    assert interval["acceptance"]["within_band"] is False
    assert interval["acceptance"]["passed"] is False


def actual_extract(db_session, extra_rows=()):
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
        *extra_rows,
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


def add_issue(db_session, *, method, target, amount, issued_at, source_id=1, cohort=None):
    db_session.add(ForecastIssuedPrediction(
        extract_id=source_id,
        extract_hash=f"{source_id:064d}"[-64:],
        cohort=cohort,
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
    assert "Manually recorded forecasts by method" in html
    assert "Paired prospective comparison" not in html
    assert "Lead days" in html
    assert "Lead days: 29" in html
    assert "90,000.00" not in html
    assert extract.content_hash in html
    focus = monitoring_focus(build_forecast_monitoring(extract), None, None)
    assert focus["counts"] == {"scored": 4, "pending": 2, "excluded": 1}
    assert next(row for row in focus["chart"] if row["method"] == "Flagged")["actual"] is None
    assert next(row for row in focus["chart"] if row["method"] == "Partial")["error"] is None
    assert 'id="monitoring-error-chart"' in html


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


def test_monitoring_without_saved_extract_renders_empty_waterfall(client, viewer_user):
    login(client, viewer_user.email, "Viewer!Pass1234")

    response = client.get("/ai-tools/forecasts/monitoring")

    assert response.status_code == 200
    assert 'id="monitoring-waterfall-data"' in response.get_data(as_text=True)


def test_cohort_monitoring_scores_each_lead_and_recorded_shutdown_zeros(
    db_session, client, viewer_user,
):
    extract = actual_extract(db_session, extra_rows=[(5, "2026-12-21", "50000")])
    db_session.add(ForecastBusinessEvent(
        name="Christmas shutdown", event_type="shutdown", scope="all",
        start_date=date(2026, 12, 24), end_date=date(2027, 1, 1),
    ))
    issues = {
        "2026-12-21": {"2026-12-28": ("0", "0"), "2027-01-04": ("80000", "120000")},
        "2026-12-28": {"2027-01-04": ("95000", "70000"), "2027-01-11": ("215000", "190000")},
        "2027-01-04": {"2027-01-11": ("170000", "150000")},
    }
    for issued, targets in issues.items():
        for target, (combined, benchmark) in targets.items():
            for method, amount in (("Combined", combined), ("same-week-last-year", benchmark)):
                db_session.add(ForecastIssuedPrediction(
                    extract_id=extract.id, extract_hash=extract.content_hash, cohort="P1-GBP-weekly-v1",
                    method=method, target_week_start=date.fromisoformat(target), forecast_gbp=Decimal(amount),
                    issued_at=datetime.fromisoformat(f"{issued}T09:00:00+00:00"),
                ))
    db_session.commit()

    monitoring = build_forecast_monitoring(extract)

    (cohort,) = monitoring["cohorts"]
    rows = {(row["method"], row["issue_lead_days"]): row for row in cohort["rows"]}
    primary = rows[("Combined", 7)]
    assert primary["primary"] is True
    assert (primary["scored"], primary["zero_actual_weeks"], primary["band_weeks"]) == (3, 1, 2)
    assert (primary["within_band"], primary["over_band"], primary["under_band"]) == (1, 0, 1)
    assert rows[("Combined", 14)]["within_band"] == 1
    assert rows[("same-week-last-year", 7)]["within_band"] == 0
    shutdown = next(
        entry for entry in monitoring["entries"]
        if entry["target_week_start"] == date(2026, 12, 28) and entry["method"] == "Combined"
    )
    assert shutdown["actual_gbp"] == 0
    assert shutdown["status"].startswith("Scored: recorded shutdown")
    comparison = cohort["paired_comparison"]
    assert comparison["paired_weeks"] == 3
    assert comparison["issue_lead_days"] == 7
    assert "52 paired" in comparison["reason"]
    assert monitoring["summaries"] == []

    login(client, viewer_user.email, "Viewer!Pass1234")
    html = client.get(f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}").get_data(as_text=True)
    assert "Cohort P1-GBP-weekly-v1" in html
    assert "7 (primary)" in html
    assert "1/2 (50.0%)" in html
    assert "recorded shutdown with no releases" in html
    focus = monitoring_focus(monitoring, None, None)
    assert focus["lead"] == 7
    assert {row["issue_lead_days"] for row in focus["entries"]} == {7}
    assert next(row for row in focus["chart"] if row["week"] == "2026-12-28")["actual"] == 0
    other_lead = client.get(
        f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}&group=P1-GBP-weekly-v1&lead=14",
    )
    assert other_lead.status_code == 200
    other_html = other_lead.get_data(as_text=True)
    assert "80,000.00" in other_html
    assert "95,000.00" not in other_html
    assert "Paired prospective comparison" not in other_html
    for query in ("group=unknown", "group=P1-GBP-weekly-v1&lead=bad", "group=P1-GBP-weekly-v1&lead=999"):
        assert client.get(
            f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}&{query}",
        ).status_code == 400


def test_monitoring_defaults_to_operational_group_and_keeps_manual_forecasts_separate(
    db_session, client, viewer_user,
):
    extract = actual_extract(db_session)
    for group in ("P1-GBP-weekly-v1", "Weekly forecast", None):
        db_session.add(ForecastIssuedPrediction(
            extract_id=extract.id, extract_hash=extract.content_hash, cohort=group,
            method="Baseline", target_week_start=date(2027, 2, 1),
            forecast_gbp=Decimal("1000"),
            issued_at=datetime(2027, 1, 25, tzinfo=timezone.utc),
        ))
    add_issue(
        db_session, method="Baseline", target="2027-01-04", amount="90000",
            issued_at="2027-01-04T06:00:00", source_id=extract.id, cohort="Weekly forecast",
    )
    add_issue(
        db_session, method="Baseline", target="2027-01-04", amount="110000",
            issued_at="2027-01-05T06:00:00", source_id=extract.id, cohort="Weekly forecast",
    )
    add_issue(
        db_session, method="SARIMA", target="2027-01-04", amount="105000",
        issued_at="2027-01-04T06:00:00", source_id=extract.id, cohort="Weekly forecast",
    )
    db_session.commit()
    monitoring = build_forecast_monitoring(extract)
    focus = monitoring_focus(monitoring, None, None)
    assert focus["group"] == "Weekly forecast"
    assert focus["lead"] == 0
    assert len(focus["entries"]) == 2
    assert focus["entries"][0]["forecast_gbp"] == Decimal("90000")
    assert focus["counts"] == {"scored": 2, "pending": 0, "excluded": 0}
    assert focus["primary"] is False
    archived = monitoring_focus(monitoring, "P1-GBP-weekly-v1", None)
    assert archived["lead"] == 7
    assert archived["primary"] is True
    waterfall = monitoring["waterfall"]
    assert waterfall["leads"] == [0, 7]
    assert len(waterfall["issues"]) == 2
    current_week_score = next(
        row for row in waterfall["scores"] if row["method"] == "Baseline"
    )
    assert current_week_score["cells"][0] == {
        "lead": 0, "wape": 10.0, "scored": 1, "within_band": 1,
        "band_weeks": 1, "within_band_percent": 100.0,
    }
    matrix_week = next(row for row in waterfall["targets"] if row["target"] == "2027-01-04")
    assert Decimal(matrix_week["actual"]) == Decimal("100000")
    assert len(matrix_week["forecasts"]) == 1
    forecasts = next(iter(matrix_week["forecasts"].values()))
    assert {method: Decimal(cell["value"]) for method, cell in forecasts.items()} == {
        "Baseline": Decimal("90000"), "SARIMA": Decimal("105000"),
    }
    assert {cell["lead"] for cell in forecasts.values()} == {0}
    manual = monitoring_focus(monitoring, "", None)
    assert len(manual["entries"]) == 1
    assert manual["entries"][0]["cohort"] is None
    assert manual["leads"] == []

    login(client, viewer_user.email, "Viewer!Pass1234")
    html = client.get(
        f"/ai-tools/forecasts/monitoring?actual_extract_id={extract.id}",
    ).get_data(as_text=True)
    assert 'value="Weekly forecast" selected' in html
    assert "Current week (issued Monday)" in html
    assert "Showing forecasts issued on the Monday the target week starts." in html
    assert "Lead days: 0" in html
    assert "Accuracy by forecast lead" in html
    assert 'id="monitoring-lead-chart"' in html
    assert 'id="monitoring-vintage-method"' in html
    assert 'id="monitoring-vintage-table"' in html
    assert 'id="monitoring-error-chart"' in html
    assert "Manually recorded forecasts by method" not in html