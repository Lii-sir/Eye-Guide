"""验证标准 JWT access token；不签发令牌、不处理密码，也不接受 ID token。"""

import math
import ssl

import jwt
from jwt import PyJWKClient
from jwt.exceptions import ExpiredSignatureError, PyJWKClientConnectionError, PyJWTError

from eyeguide.domain.identity import IdentityError, VerifiedIdentity


class JwtAccessTokenVerifier:
    """当前支持 RFC 9068 的 RS256 access token，提供方必须满足该配置约定。"""

    def __init__(self, issuer: str, audience: str, jwks_url: str, *, ca_file: str | None = None) -> None:
        self._issuer = issuer
        self._audience = audience
        # 密钥地址来自可信部署配置，而不是令牌中自带的 jku/x5u。
        context = ssl.create_default_context(cafile=ca_file) if ca_file else None
        self._keys = PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=300, timeout=5, ssl_context=context)

    def verify(self, token: str) -> VerifiedIdentity:
        if len(token) > 16_384:
            raise IdentityError("AUTH_REQUIRED", "访问令牌无效")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or header.get("typ", "").lower() not in ("at+jwt", "application/at+jwt"):
                raise IdentityError("AUTH_REQUIRED", "需要受支持的 access token")
            if header.get("crit") or not isinstance(header.get("kid"), str) or not header["kid"]:
                raise IdentityError("AUTH_REQUIRED", "访问令牌头无效")
            key = self._keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], issuer=self._issuer, audience=self._audience,
                options={"require": ["exp", "iat", "iss", "sub", "aud", "client_id", "jti"]},
            )
            for name in ("exp", "iat", "nbf"):
                if name in claims:
                    value = claims[name]
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                        raise IdentityError("AUTH_REQUIRED", "访问令牌时间无效")
            for name in ("sub", "client_id", "jti"):
                if not isinstance(claims[name], str) or not 1 <= len(claims[name]) <= 255:
                    raise IdentityError("AUTH_REQUIRED", "访问令牌身份无效")
            return VerifiedIdentity(self._issuer, claims["sub"], float(claims["exp"]))
        except ExpiredSignatureError as exc:
            raise IdentityError("AUTH_EXPIRED", "访问令牌已过期") from exc
        except PyJWKClientConnectionError as exc:
            raise IdentityError("INTERNAL_ERROR", "身份服务暂不可用", retryable=True) from exc
        except (PyJWTError, TypeError, ValueError, AttributeError) as exc:
            raise IdentityError("AUTH_REQUIRED", "访问令牌无效") from exc
