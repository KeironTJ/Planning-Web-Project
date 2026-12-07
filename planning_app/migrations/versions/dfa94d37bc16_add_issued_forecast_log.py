"""Add immutable issued forecast records."""

from alembic import op
import sqlalchemy as sa

revision = "dfa94d37bc16"
down_revision = "c8a1e47b93d5"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "forecast_issued_predictions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("extract_id", sa.Integer(), nullable=False),
        sa.Column("extract_hash", sa.String(64), nullable=False),
        sa.Column("experiment_id", sa.Integer()),
        sa.Column("method", sa.String(120), nullable=False),
        sa.Column("target_week_start", sa.Date(), nullable=False),
        sa.Column("forecast_gbp", sa.Numeric(14, 2), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by_id", sa.Integer()),
        sa.ForeignKeyConstraint(["extract_id"], ["forecast_data_extracts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["experiment_id"], ["forecast_experiments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["issued_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_forecast_issued_predictions_extract_id",
        "forecast_issued_predictions",
        ["extract_id"],
    )


def downgrade():
    op.drop_index("ix_forecast_issued_predictions_extract_id", table_name="forecast_issued_predictions")
    op.drop_table("forecast_issued_predictions")
