"""Coordinate content factory passes across workers."""

from alembic import op
import sqlalchemy as sa


revision = "r0s1t2u3v4w6"
down_revision = "q9r0s1t2u3v5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("custom_content_factory_settings", sa.Column("worker_lease_until", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("custom_content_factory_settings", "worker_lease_until")
