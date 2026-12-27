"""增加会话创建幂等记录和稳定分页索引，不修改已有会话内容。"""

from alembic import op
import sqlalchemy as sa


revision = "0003_session_requests"
down_revision = "0002_settings_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_assist_sessions_owner_page", "assist_sessions", ["user_id", "started_at", "id"])
    op.create_table(
        "request_deduplications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(48), nullable=False),
        sa.Column("key", sa.Uuid(), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "operation", "key"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["session_id"], ["assist_sessions.id"], ondelete="CASCADE"),
        sa.CheckConstraint("expires_at > created_at", name="ck_request_deduplications_expiry"),
    )


def downgrade() -> None:
    op.drop_table("request_deduplications")
    op.drop_index("ix_assist_sessions_owner_page", table_name="assist_sessions")
