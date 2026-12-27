"""为未建流期限检查建立状态/时间索引，不在迁移中重写运行中会话。"""

from alembic import op


revision = "0004_session_expiry"
down_revision = "0003_session_requests"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_assist_sessions_state_start", "assist_sessions", ["state", "started_at"])


def downgrade():
    op.drop_index("ix_assist_sessions_state_start", table_name="assist_sessions")
