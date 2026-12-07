"""Forecast preparation records, separate from operational refreshes."""

from datetime import date, datetime, timezone

from app.extensions import db


class ForecastBusinessEvent(db.Model):
    """Versioned business event for forecasting experiments."""

    __tablename__ = "forecast_business_events"
    __table_args__ = (
        db.CheckConstraint("event_type IN ('shutdown', 'promotion')", name="ck_forecast_event_type"),
        db.CheckConstraint(
            "scope IN ('all', 'customer', 'planning_group', 'epicor_group')",
            name="ck_forecast_event_scope",
        ),
        db.CheckConstraint("start_date <= end_date", name="ck_forecast_event_dates"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    event_type = db.Column(db.String(20), nullable=False)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    scope = db.Column(db.String(20), nullable=False)
    scope_key = db.Column(db.String(100), nullable=True)
    scope_label = db.Column(db.String(255), nullable=True)
    known_from = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    retired_at = db.Column(db.DateTime(timezone=True))
    retired_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    supersedes_id = db.Column(db.Integer, db.ForeignKey("forecast_business_events.id", ondelete="RESTRICT"))


class ModelCategory(db.Model):
    """User-managed descriptive group, with no built-in forecasting behaviour."""

    __tablename__ = "forecast_model_categories"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(80), nullable=False, unique=True)
    description = db.Column(db.String(255), nullable=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    legacy_value = db.Column(db.String(20), nullable=True, unique=True)

    model_classifications = db.relationship(
        "ModelClassification", back_populates="category"
    )


class ModelClassification(db.Model):
    """Assign an exact model name to a user-managed descriptive category.

    Names are trimmed but case-sensitive. Missing decisions remain unclassified,
    rather than implicitly treating every named model as equivalent. This table
    is separate from WorksOrder so COOIS refreshes retain decisions. A category
    is organizational metadata and does not directly control forecast inclusion.
    """

    __tablename__ = "forecast_model_classifications"

    id = db.Column(db.Integer, primary_key=True)
    model = db.Column(db.String(255), nullable=False, unique=True)
    category_id = db.Column(
        db.Integer,
        db.ForeignKey(
            "forecast_model_categories.id",
            ondelete="RESTRICT",
            name="fk_forecast_model_classifications_category_id",
        ),
        nullable=False,
        index=True,
    )
    updated_by_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    category = db.relationship("ModelCategory", back_populates="model_classifications")


class ForecastDataExtract(db.Model):
    """A saved local VA05 observation, not an original-intake dataset."""

    __tablename__ = "forecast_data_extracts"

    id = db.Column(db.Integer, primary_key=True)
    captured_at = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    captured_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    source = db.Column(db.String(80), nullable=False)
    rules_version = db.Column(db.String(40), nullable=False)
    row_count = db.Column(db.Integer, nullable=False)
    content_hash = db.Column(db.String(64), nullable=False)
    source_settings = db.Column(db.JSON, nullable=False)
    summary = db.Column(db.JSON, nullable=False)
    derived_from_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )

    @property
    def reference(self) -> str:
        environment = self.source_settings.get("capture_environment")
        prefix = {
            "development": "DEV",
            "production": "LIVE",
            "testing": "TEST",
        }.get(environment, "UNLABELLED")
        return f"{prefix}-{self.id}"

    @property
    def capture_identity(self) -> str:
        return f"{self.id}:{self.captured_at.isoformat()}"

    @property
    def order_period(self) -> tuple[date, date] | None:
        if "order_date_from" not in self.source_settings:
            return None
        return (
            date.fromisoformat(self.source_settings["order_date_from"]),
            date.fromisoformat(self.source_settings["order_date_to"]),
        )


class ForecastDataNote(db.Model):
    """Append-only commentary about a saved extract."""

    __tablename__ = "forecast_data_notes"

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer,
        db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    body = db.Column(db.Text, nullable=False)
    author_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    author = db.relationship("User", lazy="joined")


class ForecastFeatureDecision(db.Model):
    """Append-only feature assessment tied to a saved extract."""

    __tablename__ = "forecast_feature_decisions"
    __table_args__ = (
        db.CheckConstraint("decision IN ('test', 'defer', 'reject')", name="ck_forecast_feature_decision"),
        db.CheckConstraint(
            "availability IN ('known', 'unknown', 'unavailable')",
            name="ck_forecast_feature_availability",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    feature = db.Column(db.String(120), nullable=False)
    feature_key = db.Column(db.String(480), nullable=False)
    decision = db.Column(db.String(20), nullable=False)
    availability = db.Column(db.String(20), nullable=False)
    coverage = db.Column(db.Text, nullable=False)
    evidence = db.Column(db.Text, nullable=False)
    cutoff_details = db.Column(db.Text, nullable=False)
    rationale = db.Column(db.Text, nullable=False)
    author_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    author = db.relationship("User", lazy="joined")


class ForecastDataRecord(db.Model):
    """Whitelisted observed values and findings, preserved across refreshes."""

    __tablename__ = "forecast_data_records"
    __table_args__ = (
        db.UniqueConstraint(
            "extract_id", "source_row_id",
            name="uq_forecast_extract_source_row",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer,
        db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    source_row_id = db.Column(db.Integer, nullable=False)
    data = db.Column(db.JSON, nullable=False)
    findings = db.Column(db.JSON, nullable=False)
    has_findings = db.Column(db.Boolean, nullable=False)

    decisions = db.relationship(
        "ForecastDataDecision", order_by="ForecastDataDecision.id.desc()",
        lazy="selectin",
    )


class ForecastReleaseAdjustment(db.Model):
    """Append-only evidence for a release-level planning adjustment."""

    __tablename__ = "forecast_release_adjustments"
    __table_args__ = (
        db.CheckConstraint("action IN ('correct', 'exclude', 'clear')", name="ck_forecast_adjustment_action"),
    )

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    order_num = db.Column(db.Integer, nullable=False)
    order_line = db.Column(db.Integer, nullable=False)
    rel_num = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(12), nullable=False)
    corrections = db.Column(db.JSON, nullable=False)
    rationale = db.Column(db.Text, nullable=False)
    order_signature = db.Column(db.String(64), nullable=False)
    reused_from_id = db.Column(
        db.Integer, db.ForeignKey("forecast_release_adjustments.id", ondelete="RESTRICT"),
    )
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))


class ForecastRowExclusion(db.Model):
    """Append-only exclusion evidence for an individual saved row."""

    __tablename__ = "forecast_row_exclusions"
    __table_args__ = (
        db.CheckConstraint("action IN ('exclude', 'clear')", name="ck_forecast_row_exclusion_action"),
    )

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    record_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_records.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    action = db.Column(db.String(12), nullable=False)
    rationale = db.Column(db.Text, nullable=False)
    reused_from_id = db.Column(
        db.Integer, db.ForeignKey("forecast_row_exclusions.id", ondelete="RESTRICT"),
    )
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    record = db.relationship("ForecastDataRecord", lazy="joined")


class ForecastDataDecision(db.Model):
    """Append-only evidence; never changes or excludes source rows."""

    __tablename__ = "forecast_data_decisions"
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('investigate', 'accepted', 'source_correction')",
            name="ck_forecast_data_decision_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    record_id = db.Column(
        db.Integer,
        db.ForeignKey("forecast_data_records.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    status = db.Column(db.String(30), nullable=False)
    rationale = db.Column(db.Text, nullable=False)
    remember = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    reused_from_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_decisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewed_by_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at = db.Column(
        db.DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    reused_from = db.relationship("ForecastDataDecision", remote_side=[id], foreign_keys=[reused_from_id])


class ForecastExperiment(db.Model):
    """Persist a development comparison and its immutable extract provenance."""

    __tablename__ = "forecast_experiments"

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    extract_hash = db.Column(db.String(64), nullable=False)
    requested_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    requested_at = db.Column(db.DateTime(timezone=True), nullable=False)
    finished_at = db.Column(db.DateTime(timezone=True))
    status = db.Column(db.String(20), nullable=False)
    active_key = db.Column(db.String(20), unique=True)
    error = db.Column(db.Text)
    kind = db.Column(db.String(20))
    result = db.Column(db.JSON)
    display_summary = db.Column(db.JSON)


class ForecastIssuedPrediction(db.Model):
    """Append-only record of a forecast value issued for a future whole week."""

    __tablename__ = "forecast_issued_predictions"

    id = db.Column(db.Integer, primary_key=True)
    extract_id = db.Column(
        db.Integer, db.ForeignKey("forecast_data_extracts.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    extract_hash = db.Column(db.String(64), nullable=False)
    experiment_id = db.Column(
        db.Integer, db.ForeignKey("forecast_experiments.id", ondelete="RESTRICT"),
    )
    cohort = db.Column(db.String(60), index=True)
    method = db.Column(db.String(120), nullable=False)
    target_week_start = db.Column(db.Date, nullable=False)
    forecast_gbp = db.Column(db.Numeric(14, 2), nullable=False)
    issued_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc),
    )
    issued_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
