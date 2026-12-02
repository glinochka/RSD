"""Limit paid chat-monitor requests and coordinate queue processing."""

from alembic import op
import sqlalchemy as sa


revision = "s1t2u3v4w5x7"
down_revision = "r0s1t2u3v4w6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("custom_automations", sa.Column("chat_monitor_lease_until", sa.DateTime(), nullable=True))
    op.create_table(
        "custom_chat_monitor_llm_budget",
        sa.Column("utc_day", sa.Date(), primary_key=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("utc_hour", sa.DateTime(), nullable=False),
        sa.Column("hourly_attempts", sa.Integer(), nullable=False),
        sa.Column("retry_after", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("custom_chat_monitor_llm_budget")
    op.drop_column("custom_automations", "chat_monitor_lease_until")
