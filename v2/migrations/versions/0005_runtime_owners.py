"""增加实例租约和会话所有权，旧的无归属记录保持 NULL，不推断实例失效。"""

from alembic import op
import sqlalchemy as sa


revision = "0005_runtime_owners"
down_revision = "0004_session_expiry"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "runtime_instances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("renewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("state IN ('active', 'closed', 'expired')", name="ck_runtime_instances_state"),
        sa.CheckConstraint("lease_expires_at >= renewed_at", name="ck_runtime_instances_lease"),
    )
    op.create_index("ix_runtime_instances_lease", "runtime_instances", ["state", "lease_expires_at"])
    if op.get_context().dialect.name == "sqlite":
        # 原地加可空引用，避免 batch 重建父表触发幂等记录的外键级联删除。
        op.execute("ALTER TABLE assist_sessions ADD COLUMN runtime_instance_id CHAR(32) REFERENCES runtime_instances(id)")
    else:
        op.add_column("assist_sessions", sa.Column("runtime_instance_id", sa.Uuid(), nullable=True))
        op.create_foreign_key("fk_assist_sessions_runtime", "assist_sessions", "runtime_instances",
                              ["runtime_instance_id"], ["id"])
    op.create_index("ix_assist_sessions_runtime_instance_id", "assist_sessions", ["runtime_instance_id"])


def downgrade():
    op.drop_index("ix_assist_sessions_runtime_instance_id", table_name="assist_sessions")
    if op.get_context().dialect.name != "sqlite":
        op.drop_constraint("fk_assist_sessions_runtime", "assist_sessions", type_="foreignkey")
    op.drop_column("assist_sessions", "runtime_instance_id")
    op.drop_index("ix_runtime_instances_lease", table_name="runtime_instances")
    op.drop_table("runtime_instances")
