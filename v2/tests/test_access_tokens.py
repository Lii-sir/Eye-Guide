"""令牌校验不通过真实用户凭据，覆盖常见混淆与无效输入。"""

import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.exceptions import PyJWKClientConnectionError

from eyeguide.domain.identity import IdentityError
from eyeguide.entrypoints.api.service_config import ServiceConfig
from identity_support import ISSUER, TokenFixture


class AccessTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tokens = TokenFixture()

    def test_valid_access_token(self) -> None:
        with self.tokens.mock_jwks():
            identity = self.tokens.verifier.verify(self.tokens.token())
        self.assertEqual((identity.issuer, identity.subject), (ISSUER, "alice"))

    def test_invalid_claims_types_and_missing_claims(self) -> None:
        cases = [
            self.tokens.token(overrides={"aud": "another-service"}),
            self.tokens.token(overrides={"iss": "https://wrong.example.invalid"}),
            self.tokens.token(overrides={"nbf": int(time.time()) + 600}),
            self.tokens.token(overrides={"exp": True}),
            self.tokens.token(overrides={"sub": "a" * 256}),
            self.tokens.token(remove=("exp",)),
            self.tokens.token(remove=("client_id",)),
            self.tokens.token(headers={"typ": "JWT"}),
            self.tokens.token(headers={"crit": ["unknown-extension"]}),
            "not-a-jwt", "x" * 16385,
        ]
        with self.tokens.mock_jwks():
            for token in cases:
                with self.subTest(length=len(token)), self.assertRaises(IdentityError):
                    self.tokens.verifier.verify(token)

    def test_expired_token_has_specific_code(self) -> None:
        with self.tokens.mock_jwks(), self.assertRaises(IdentityError) as caught:
            self.tokens.verifier.verify(self.tokens.token(overrides={"exp": int(time.time()) - 10}))
        self.assertEqual(caught.exception.code, "AUTH_EXPIRED")

    def test_invalid_signature(self) -> None:
        wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with self.tokens.mock_jwks(), self.assertRaises(IdentityError) as caught:
            self.tokens.verifier.verify(self.tokens.token(key=wrong_key))
        self.assertEqual(caught.exception.code, "AUTH_REQUIRED")

    def test_key_service_failure_is_retryable(self) -> None:
        # 使用冷缓存验证网络失败；已缓存的有效公钥不应因为短暂断网而失效。
        tokens = TokenFixture()
        with patch.object(tokens.verifier._keys, "fetch_data", side_effect=PyJWKClientConnectionError("private detail")):
            with self.assertRaises(IdentityError) as caught:
                tokens.verifier.verify(tokens.token())
        self.assertTrue(caught.exception.retryable)
        self.assertNotIn("private detail", caught.exception.message)

    def test_configuration_fails_closed(self) -> None:
        with patch.dict("os.environ", {}, clear=True), self.assertRaises(ValueError):
            ServiceConfig.from_environment()
        values = {
            "EYEGUIDE_DATABASE_URL": "postgresql+psycopg://user:password@localhost/unused",
            "EYEGUIDE_OIDC_ISSUER": ISSUER, "EYEGUIDE_OIDC_AUDIENCE": "eyeguide-api",
            "EYEGUIDE_OIDC_JWKS_URL": "http://insecure.example.invalid/jwks",
        }
        with patch.dict("os.environ", values, clear=True), self.assertRaises(ValueError):
            ServiceConfig.from_environment()
