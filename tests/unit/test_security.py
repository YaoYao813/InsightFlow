"""Password hashing, JWT validation and scope matching."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.auth import has_scope
from app.core.config import Settings
from app.core.errors import AuthError
from app.core.security import (
    JWT_ALGORITHM,
    JWT_ISSUER,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_password_hash_roundtrip() -> None:
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("pbkdf2_sha256$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)
    assert not verify_password("", encoded)
    assert verify_password("x", "not-a-valid-hash") is False


def test_password_hash_is_salted() -> None:
    assert hash_password("same") != hash_password("same")


def test_jwt_roundtrip() -> None:
    settings = Settings(
        jwt_secret="unit-test-secret-that-is-long-enough-for-hs256",
        jwt_expire_minutes=10,
    )
    user_id = uuid.uuid4()
    token, expires_in = create_access_token(
        user_id=user_id,
        username="alice",
        roles=["finance"],
        scopes=["chat:ask", "metric:read"],
        settings=settings,
    )
    assert expires_in == 600
    payload = decode_access_token(token, settings)
    assert payload["sub"] == str(user_id)
    assert payload["roles"] == ["finance"]
    assert payload["scopes"] == ["chat:ask", "metric:read"]


def test_expired_or_tampered_token_is_rejected() -> None:
    settings = Settings(jwt_secret="unit-test-secret-that-is-long-enough-for-hs256")
    expired = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iss": JWT_ISSUER,
            "exp": datetime.now(UTC) - timedelta(minutes=1),
        },
        settings.jwt_secret,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(AuthError):
        decode_access_token(expired, settings)

    token, _ = create_access_token(
        user_id=uuid.uuid4(),
        username="alice",
        roles=[],
        scopes=[],
        settings=settings,
    )
    with pytest.raises(AuthError):
        decode_access_token(token + "x", settings)


def test_scope_matching() -> None:
    assert has_scope(["chat:ask"], ["chat:ask"])
    assert has_scope(["*"], ["anything"])
    assert has_scope(["admin:*"], ["chat:ask"])
    assert has_scope(["metric:*"], ["metric:read"])
    assert not has_scope(["metric:read"], ["chat:ask"])
    assert not has_scope([], ["chat:ask"])
    assert has_scope([], [])
