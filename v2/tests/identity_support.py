"""身份测试的真实签名令牌与隔离数据库，不用于运行中的服务。"""

from pathlib import Path
import time
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

from eyeguide.adapters.access_tokens import JwtAccessTokenVerifier


PROJECT_ROOT = Path(__file__).resolve().parents[1]
ISSUER = "https://issuer.example.invalid"
AUDIENCE = "eyeguide-api"


def migrate(database, revision="head") -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


class TokenFixture:
    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.verifier = JwtAccessTokenVerifier(ISSUER, AUDIENCE, ISSUER + "/jwks")
        public = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        public.update(kid="test-key", use="sig", alg="RS256")
        self.jwks = {"keys": [public]}

    def mock_jwks(self):
        # 仅替换远程取公钥的 I/O；签名、发行者、受众和时间校验执行真实代码。
        return patch.object(self.verifier._keys, "fetch_data", return_value=self.jwks)

    def token(self, subject="alice", overrides=None, headers=None, key=None, remove=()) -> str:
        now = int(time.time())
        claims = {
            "iss": ISSUER, "aud": AUDIENCE, "sub": subject, "iat": now, "exp": now + 300,
            "client_id": "android-test", "jti": str(uuid4()),
        }
        claims.update(overrides or {})
        for name in remove:
            claims.pop(name, None)
        return jwt.encode(claims, key or self.key, algorithm="RS256",
                          headers={"typ": "at+jwt", "kid": "test-key", **(headers or {})})
