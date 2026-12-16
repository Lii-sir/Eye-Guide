"""创建用户偏好与辅助会话持久化表。"""

from alembic import op
import sqlalchemy as sa


revision = "0002_settings_sessions"
down_revision = "0001_identity_devices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_settings",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("speech_enabled", sa.Boolean(), nullable=False),
        sa.Column("speech_rate", sa.Float(), nullable=False),
        sa.Column("reminder_detail", sa.String(16), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.CheckConstraint("schema_version = 1", name="ck_user_settings_schema_version"),
        sa.CheckConstraint("revision >= 0", name="ck_user_settings_revision"),
        sa.CheckConstraint("speech_rate >= 0.5 AND speech_rate <= 2.0", name="ck_user_settings_speech_rate"),
        sa.CheckConstraint("reminder_detail IN ('normal', 'detailed')", name="ck_user_settings_detail"),
    )
    op.create_table(
        "assist_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(32), nullable=True),
        sa.Column("frames_received", sa.Integer(), nullable=False),
        sa.Column("frames_processed", sa.Integer(), nullable=False),
        sa.Column("frames_dropped", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["device_id"], ["devices.id"]),
        sa.CheckConstraint(
            "state IN ('created', 'active', 'stopping', 'ended', 'interrupted')",
            name="ck_assist_sessions_state",
        ),
        sa.CheckConstraint(
            "((state IN ('ended', 'interrupted')) AND ended_at IS NOT NULL AND end_reason IS NOT NULL) "
            "OR ((state NOT IN ('ended', 'interrupted')) AND ended_at IS NULL AND end_reason IS NULL)",
            name="ck_assist_sessions_terminal",
        ),
        sa.CheckConstraint("frames_received >= 0", name="ck_assist_sessions_received"),
        sa.CheckConstraint("frames_processed >= 0", name="ck_assist_sessions_processed"),
        sa.CheckConstraint("frames_dropped >= 0", name="ck_assist_sessions_dropped"),
    )
    op.create_index("ix_assist_sessions_user_id", "assist_sessions", ["user_id"])
    op.create_index("ix_assist_sessions_device_id", "assist_sessions", ["device_id"])


def downgrade() -> None:
    op.drop_index("ix_assist_sessions_device_id", table_name="assist_sessions")
    op.drop_index("ix_assist_sessions_user_id", table_name="assist_sessions")
    op.drop_table("assist_sessions")
    op.drop_table("user_settings")
