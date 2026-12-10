"""Token helpers. Tokens are high-entropy random strings; only their SHA-256 is stored."""

import hashlib
import hmac
import logging
import secrets
from functools import lru_cache

logger = logging.getLogger(__name__)

TOKEN_BYTES = 32  # 256 bits


def generate_token() -> str:
    """Return a URL-safe random token (43 chars for 32 bytes)."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """SHA-256 hex digest (64 lowercase hex chars). A fast hash is fine here because
    tokens carry 256 bits of entropy; it is NOT suitable for low-entropy secrets."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def _ephemeral_secret() -> bytes:
    # Only reachable outside prod (prod requires SESSION_SECRET, see Settings).
    logger.warning("SESSION_SECRET is empty; using a per-process random secret")
    return secrets.token_bytes(32)


def derive_key(secret: str, context: bytes) -> bytes:
    """A key for one purpose (`context`), so SESSION_SECRET can serve several safely."""
    return hmac.new(secret.encode("utf-8") or _ephemeral_secret(), context, hashlib.sha256).digest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def verify_token(token: str, expected_hash: str) -> bool:
    return constant_time_equals(hash_token(token), expected_hash)
