"""Creates the message queue.

Created On 29 December 2026
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True),
        sa.Column("digest", sa.String(64), nullable=False, unique=True),
        sa.Column("partition", sa.String(64), nullable=False),
        sa.Column("message_type", sa.String(20), nullable=False),
        sa.Column("control_id", sa.String(200), nullable=False),
        sa.Column("payload", sa.LargeBinary, nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.String(300)),
        sa.Column("error_detail", sa.LargeBinary),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_messages_pending", "messages", ["partition", "id"],
                    postgresql_where=sa.text("status = 'pending'"))
    op.create_index("ix_messages_status", "messages", ["status", "next_attempt_at"])


def downgrade() -> None:
    op.drop_table("messages")
