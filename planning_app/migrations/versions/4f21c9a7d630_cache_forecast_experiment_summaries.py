"""Cache compact forecast experiment summaries."""

import sqlalchemy as sa
from alembic import op

revision = "4f21c9a7d630"
down_revision = "dfa94d37bc16"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("forecast_experiments", sa.Column("kind", sa.String(20), nullable=True))
    op.add_column("forecast_experiments", sa.Column("display_summary", sa.JSON(), nullable=True))
    experiments = sa.Table(
        "forecast_experiments", sa.MetaData(),
        sa.Column("id", sa.Integer()),
        sa.Column("result", sa.JSON()),
        sa.Column("kind", sa.String(20)),
    )
    connection = op.get_bind()
    run_ids = connection.execute(sa.select(experiments.c.id)).scalars().all()
    for run_id in run_ids:
        result = connection.execute(
            sa.select(experiments.c.result).where(experiments.c.id == run_id),
        ).scalar_one_or_none()
        result = result if isinstance(result, dict) else {}
        kind = result.get("kind")
        if kind not in ("comparison", "tuning"):
            kind = "tuning" if result.get("schema") == "rolling-v1" else "comparison"
        connection.execute(
            experiments.update().where(experiments.c.id == run_id).values(kind=kind),
        )


def downgrade():
    with op.batch_alter_table("forecast_experiments") as batch_op:
        batch_op.drop_column("display_summary")
        batch_op.drop_column("kind")
