from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260622_02"
down_revision: str | None = "20260621_01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "episodes",
        sa.Column(
            "discovered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.add_column(
        "scans",
        sa.Column("trigger", sa.String(20), nullable=False, server_default="manual"),
    )
    op.create_table(
        "monitor_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("keywords_text", sa.Text(), nullable=False),
        sa.Column("run_time_local", sa.String(5), nullable=False),
    )
    op.create_table(
        "monitor_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("local_date", sa.String(10), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discovered_count", sa.Integer(), nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("queued_count", sa.Integer(), nullable=False),
        sa.Column("deferred_count", sa.Integer(), nullable=False),
        sa.Column("error_summary", sa.Text(), nullable=True),
    )
    op.create_table(
        "episode_matches",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "episode_id", sa.Integer(), sa.ForeignKey("episodes.id"), nullable=False, unique=True
        ),
        sa.Column("matched_keywords_json", sa.Text(), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("scan_id", sa.Integer(), sa.ForeignKey("scans.id"), nullable=True, unique=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_episode_matches_state", "episode_matches", ["state"])


def downgrade() -> None:
    op.drop_index("ix_episode_matches_state", table_name="episode_matches")
    op.drop_table("episode_matches")
    op.drop_table("monitor_runs")
    op.drop_table("monitor_settings")
    op.drop_column("scans", "trigger")
    op.drop_column("episodes", "discovered_at")
