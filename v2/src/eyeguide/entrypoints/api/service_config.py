"""新接口的部署配置：缺失配置即拒绝启动，不回退到固定测试用户。"""

import os
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from pathlib import Path


@dataclass(frozen=True)
class ServiceConfig:
    database_url: str = field(repr=False)
    issuer: str
    audience: str
    jwks_url: str
    oidc_ca_file: str | None = None

    @classmethod
    def from_environment(cls) -> "ServiceConfig":
        names = ("EYEGUIDE_DATABASE_URL", "EYEGUIDE_OIDC_ISSUER", "EYEGUIDE_OIDC_AUDIENCE", "EYEGUIDE_OIDC_JWKS_URL")
        values = [os.environ.get(name, "").strip() for name in names]
        missing = [name for name, value in zip(names, values) if not value]
        if missing:
            raise ValueError("缺少配置：" + ", ".join(missing))
        database_url, issuer, audience, jwks_url = values
        if not database_url.startswith("postgresql+psycopg://"):
            raise ValueError("生产入口需要 postgresql+psycopg 数据库 URL")
        for name, value in (("issuer", issuer), ("jwks_url", jwks_url)):
            parsed = urlsplit(value)
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or len(value) > 512):
                raise ValueError(name + " 必须是无凭据、查询参数或片段的 HTTPS 地址")
        ca = os.environ.get("EYEGUIDE_OIDC_CA_FILE", "").strip() or None
        if ca and (not Path(ca).is_absolute() or not Path(ca).is_file()):
            raise ValueError("OIDC私有CA需为存在的绝对路径；不改变系统信任库")
        return cls(database_url, issuer, audience, jwks_url, ca)
