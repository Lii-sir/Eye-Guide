"""迁移使用环境变量中的连接串，或测试显式提供的连接；不在配置文件保存密码。"""

import os

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from eyeguide.adapters.identity_models import IdentityBase


config = context.config


def configure(connection) -> None:
    context.configure(connection=connection, target_metadata=IdentityBase.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    url = os.environ["EYEGUIDE_DATABASE_URL"]
    context.configure(url=url, target_metadata=IdentityBase.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
elif config.attributes.get("connection") is not None:
    configure(config.attributes["connection"])
else:
    engine = create_engine(os.environ["EYEGUIDE_DATABASE_URL"], poolclass=NullPool, hide_parameters=True)
    try:
        with engine.connect() as connection:
            configure(connection)
    finally:
        engine.dispose()
