"""Identify issued forecasts that belong to a frozen evaluation cohort."""

import sqlalchemy as sa
from alembic import op

revision = "b83e5d1c2a47"
down_revision = "4f21c9a7d630"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("forecast_issued_predictions") as batch_op:
        batch_op.add_column(sa.Column("cohort", sa.String(60), nullable=True))
        batch_op.create_index("ix_forecast_issued_predictions_cohort", ["cohort"])


def downgrade():
    with op.batch_alter_table("forecast_issued_predictions") as batch_op:
        batch_op.drop_index("ix_forecast_issued_predictions_cohort")
        batch_op.drop_column("cohort")
