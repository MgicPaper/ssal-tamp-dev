"""Validation of the post-login `next` parameter (open-redirect defence, ARCHITECTURE.md 5-4)."""

from urllib.parse import urlsplit

MAX_NEXT_LEN = 512
DEFAULT_NEXT = "/"


def safe_next(value: str | None) -> str:
    """Return `value` if it is a same-origin relative path, else "/".

    Accepted: starts with exactly one "/", printable ASCII only (no spaces, control
    characters or non-ASCII; browsers percent-encode those), no backslashes anywhere,
    no scheme or authority, at most 512 chars. Browsers treat "\\" like "/" and strip
    tabs/newlines, so "/\\evil.com" and "/\\t/evil.com" would otherwise become
    "//evil.com" (protocol-relative -> off-site).
    """
    if not value or len(value) > MAX_NEXT_LEN:
        return DEFAULT_NEXT
    if not value.startswith("/") or value.startswith("//"):
        return DEFAULT_NEXT
    if any(not (0x21 <= ord(c) <= 0x7E) for c in value) or "\\" in value:
        return DEFAULT_NEXT
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return DEFAULT_NEXT
    return value
