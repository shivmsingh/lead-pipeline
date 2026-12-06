"""Initial tables.

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

from lead_pipeline.models import Json

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

ts = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("domain", sa.String(255), unique=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("normalized_name", sa.String(255), nullable=False),
        sa.Column("website", sa.String(500)),
        sa.Column("country", sa.String(100)),
        sa.Column("employee_count", sa.Integer),
        sa.Column("industry", sa.String(255)),
        sa.Column("description", sa.Text),
        sa.Column("sources", Json, nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("score_reasons", Json, nullable=False),
        sa.Column("hubspot_id", sa.String(50)),
        sa.Column("created_at", ts, nullable=False),
        sa.Column("updated_at", ts, nullable=False),
        sa.Column("last_synced_at", ts),
    )
    op.create_index("ix_companies_normalized_name", "companies", ["normalized_name"])
    op.create_index("ix_companies_sync", "companies", ["updated_at", "last_synced_at"])

    op.create_table(
        "raw_records",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("external_id", sa.String(200), nullable=False),
        sa.Column("payload", Json, nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("fetched_at", ts, nullable=False),
        sa.Column("processed_at", ts),
        sa.Column("company_id", sa.Integer, sa.ForeignKey("companies.id")),
        sa.UniqueConstraint("source", "external_id"),
    )
    op.create_index("ix_raw_records_processed_at", "raw_records", ["processed_at"])
    op.create_index("ix_raw_records_company_id", "raw_records", ["company_id"])

    op.create_table(
        "run_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("step", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("records_in", sa.Integer, nullable=False),
        sa.Column("records_out", sa.Integer, nullable=False),
        sa.Column("records_failed", sa.Integer, nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("started_at", ts, nullable=False),
        sa.Column("finished_at", ts),
    )
    op.create_index("ix_run_log_run_id", "run_log", ["run_id"])


def downgrade() -> None:
    op.drop_table("run_log")
    op.drop_table("raw_records")
    op.drop_table("companies")
