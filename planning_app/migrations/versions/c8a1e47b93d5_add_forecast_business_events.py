"""Add versioned forecasting business events."""

from alembic import op
import sqlalchemy as sa

revision = "c8a1e47b93d5"
down_revision = "b2869ef07c41"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "forecast_business_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("scope_key", sa.String(100)),
        sa.Column("scope_label", sa.String(255)),
        sa.Column("known_from", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Integer()),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.Column("retired_by_id", sa.Integer()),
        sa.Column("supersedes_id", sa.Integer()),
        sa.CheckConstraint("event_type IN ('shutdown', 'promotion')", name="ck_forecast_event_type"),
        sa.CheckConstraint(
            "scope IN ('all', 'customer', 'planning_group', 'epicor_group')",
            name="ck_forecast_event_scope",
        ),
        sa.CheckConstraint("start_date <= end_date", name="ck_forecast_event_dates"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["retired_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["supersedes_id"], ["forecast_business_events.id"], ondelete="RESTRICT"),
    )


def downgrade():
    op.drop_table("forecast_business_events")
