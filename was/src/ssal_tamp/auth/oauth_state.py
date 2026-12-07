"""Signed, short-lived cookie carrying the OAuth `state` and validated `next`.

Format: base64url(JSON payload) "." base64url(HMAC-SHA256(key, payload)). The key is
derived from SESSION_SECRET. The payload also carries its own expiry so a replayed
cookie is rejected server-side even if the browser kept it.
"""

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import dataclass
from functools import lru_cache

from ssal_tamp.auth.next_url import safe_next
from ssal_tamp.core.config import Settings
from ssal_tamp.models.base import utcnow

logger = logging.getLogger(__name__)

# Plain-http dev: unprefixed, scoped to the Kakao routes. With Secure cookies (https or
# prod): `__Host-` prefix, which the browser only accepts with Secure, Path=/ and no
# Domain, so an injected (MITM / sibling-subdomain) state cookie is impossible.
STATE_COOKIE_NAME = "sst_oauth_state"
STATE_COOKIE_PATH = "/api/auth/kakao"
SECURE_STATE_COOKIE_NAME = "__Host-sst_oauth_state"
SECURE_STATE_COOKIE_PATH = "/"
STATE_TTL_SECONDS = 600
_KEY_CONTEXT = b"ssal-tamp/oauth-state/v1"


def state_cookie_name(settings: Settings) -> str:
    return SECURE_STATE_COOKIE_NAME if settings.secure_cookies else STATE_COOKIE_NAME


def state_cookie_path(settings: Settings) -> str:
    return SECURE_STATE_COOKIE_PATH if settings.secure_cookies else STATE_COOKIE_PATH


@dataclass(frozen=True)
class OAuthState:
    state: str
    next: str


@lru_cache(maxsize=1)
def _ephemeral_key() -> bytes:
    # Only reachable outside prod (prod requires SESSION_SECRET, see Settings).
    logger.warning("SESSION_SECRET is empty; using a per-process random key for OAuth state")
    return secrets.token_bytes(32)


def _key(settings: Settings) -> bytes:
    secret = settings.session_secret.get_secret_value()
    if not secret:
        return _ephemeral_key()
    # Domain-separate so SESSION_SECRET can be reused for other purposes later.
    return hmac.new(secret.encode("utf-8"), _KEY_CONTEXT, hashlib.sha256).digest()


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64d(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def encode_state_cookie(state: OAuthState, settings: Settings) -> str:
    exp = int(utcnow().timestamp()) + STATE_TTL_SECONDS
    payload = json.dumps(
        {"s": state.state, "n": state.next, "e": exp}, separators=(",", ":")
    ).encode("utf-8")
    sig = hmac.new(_key(settings), payload, hashlib.sha256).digest()
    return f"{_b64e(payload)}.{_b64e(sig)}"


def decode_state_cookie(value: str | None, settings: Settings) -> OAuthState | None:
    """Return the state if the cookie is well-formed, correctly signed and unexpired."""
    if not value or value.count(".") != 1:
        return None
    payload_b64, sig_b64 = value.split(".")
    try:
        payload = _b64d(payload_b64)
        sig = _b64d(sig_b64)
    except binascii.Error, ValueError:
        return None
    expected = hmac.new(_key(settings), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(payload)
        state, next_, exp = data["s"], data["n"], data["e"]
    except ValueError, KeyError, TypeError:
        return None
    if not isinstance(state, str) or not isinstance(next_, str) or not isinstance(exp, int):
        return None
    if exp < utcnow().timestamp():
        return None
    # Defence in depth: `next` was validated before signing; re-validate anyway.
    return OAuthState(state=state, next=safe_next(next_))
