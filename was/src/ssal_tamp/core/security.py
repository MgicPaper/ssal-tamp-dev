"""Token helpers. Tokens are high-entropy random strings; only their SHA-256 is stored."""

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32  # 256 bits


def generate_token() -> str:
    """Return a URL-safe random token (43 chars for 32 bytes)."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """SHA-256 hex digest (64 lowercase hex chars). A fast hash is fine here because
    tokens carry 256 bits of entropy; it is NOT suitable for low-entropy secrets."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def verify_token(token: str, expected_hash: str) -> bool:
    return constant_time_equals(hash_token(token), expected_hash)
