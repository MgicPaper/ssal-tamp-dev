"""Application settings, loaded from environment variables and `.env`."""

import ipaddress
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def normalize_origin(url: str) -> str | None:
    """Return "scheme://host[:port]" (lowercased, default port dropped) or None if `url`
    is not an absolute http(s) URL."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in _DEFAULT_PORTS or not host:
        return None
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def is_loopback_url(url: str) -> bool:
    """True if `url` is an http(s) URL whose host is localhost / 127.0.0.1 / [::1]."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in _DEFAULT_PORTS and (parts.hostname or "") in LOOPBACK_HOSTS


_PRIVATE_V4 = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
_IPV6_ULA = ipaddress.ip_network("fc00::/7")


def is_private_network_url(url: str) -> bool:
    """True if `url` is an http(s) URL whose host is an IP literal in a private IPv4 range
    (10/8, 172.16/12, 192.168/16) or IPv6 ULA (fc00::/7). Hostnames never qualify (they
    can resolve anywhere), nor do public, link-local or loopback addresses."""
    try:
        parts = urlsplit(url)
        ip = ipaddress.ip_address(parts.hostname or "")
    except ValueError:
        return False
    if parts.scheme.lower() not in _DEFAULT_PORTS:
        return False
    if isinstance(ip, ipaddress.IPv4Address):
        return any(ip in net for net in _PRIVATE_V4)
    return ip.ipv4_mapped is None and ip in _IPV6_ULA


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Fail closed: a deploy that forgets APP_ENV gets the prod checks, no docs, no dev
    # origins and no dev login. Local development must set APP_ENV=dev explicitly.
    app_env: Literal["dev", "test", "prod"] = "prod"

    # mysql+aiomysql://user:pass@host:3306/db?charset=utf8mb4
    database_url: str = "mysql+aiomysql://ssal:ssal@127.0.0.1:3306/ssal_tamp?charset=utf8mb4"

    kakao_rest_api_key: SecretStr = SecretStr("")
    kakao_client_secret: SecretStr = SecretStr("")
    # Admin key: used to call the unlink API on withdrawal and to authenticate Kakao's
    # unlink-callback webhook. Server-side only; never logged.
    kakao_admin_key: SecretStr = SecretStr("")
    # Kakao authenticates the unlink webhook with the app's *primary* admin key
    # (대표 어드민 키) while the unlink API takes the service app admin key; for a normal
    # single app these are the same key. Set this only if they differ.
    kakao_webhook_admin_key: SecretStr = SecretStr("")
    # Optional: if set, the webhook's app_id must match it.
    kakao_app_id: str = ""
    kakao_redirect_uri: str = "http://localhost:8000/api/auth/kakao/callback"

    session_secret: SecretStr = SecretStr("")
    public_base_url: str = "http://localhost:5173"

    qr_token_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    # Sliding session lifetime; refreshed once less than half remains...
    session_ttl_days: int = Field(default=60, ge=1)
    # ...but never beyond created_at + this, however often it is used.
    session_absolute_days: int = Field(default=180, ge=1)

    # Max QR tokens one store may issue per rolling hour (caps damage from a leaked key).
    qr_issue_limit_per_hour: int = Field(default=120, ge=1, le=10000)

    # Extra origins accepted by the CSRF Origin check, comma-separated
    # (e.g. "http://127.0.0.1:5173"). PUBLIC_BASE_URL's origin is always accepted, and in
    # dev http://localhost:5173 / http://127.0.0.1:5173 are too.
    allowed_origins: str = ""

    # POST /api/auth/dev/login (log in as any kakao_id without Kakao). Only registered when
    # APP_ENV=dev AND this is true AND PUBLIC_BASE_URL is a loopback origin (or, with
    # DEV_LOGIN_ALLOW_PRIVATE_NETWORK=true, a private-network IP for phone testing on a LAN).
    dev_login_enabled: bool = False
    dev_login_allow_private_network: bool = False

    kakao_http_timeout_seconds: float = 5.0

    @property
    def is_prod(self) -> bool:
        return self.app_env == "prod"

    @property
    def secure_cookies(self) -> bool:
        """Set `Secure` on cookies when served over https or in prod (covers staging)."""
        return self.is_prod or self.public_base_url.lower().startswith("https://")

    @property
    def dev_login_active(self) -> bool:
        return (
            self.app_env == "dev"
            and self.dev_login_enabled
            and (
                is_loopback_url(self.public_base_url)
                or (
                    self.dev_login_allow_private_network
                    and is_private_network_url(self.public_base_url)
                )
            )
        )

    @property
    def webhook_admin_key(self) -> str:
        return (
            self.kakao_webhook_admin_key.get_secret_value()
            or self.kakao_admin_key.get_secret_value()
        )

    @property
    def dev_login_on_lan(self) -> bool:
        return self.dev_login_active and not is_loopback_url(self.public_base_url)

    @property
    def docs_enabled(self) -> bool:
        return self.app_env == "dev"

    @property
    def csrf_trusted_origins(self) -> frozenset[str]:
        """Normalized origins allowed to send state-changing /api requests."""
        candidates = [self.public_base_url, *self.allowed_origins.split(",")]
        if self.app_env == "dev":
            candidates += list(DEV_ORIGINS)
        origins = (normalize_origin(c.strip()) for c in candidates if c.strip())
        return frozenset(o for o in origins if o is not None)

    @model_validator(mode="after")
    def _check_prod_secrets(self) -> Settings:
        if self.app_env == "prod":
            missing = [
                name
                for name in ("kakao_rest_api_key", "kakao_client_secret", "session_secret")
                if not getattr(self, name).get_secret_value()
            ]
            if missing:
                hint = (
                    ""
                    if "app_env" in self.model_fields_set
                    else " (APP_ENV is not set, so it defaulted to prod; set APP_ENV=dev locally)"
                )
                raise ValueError(f"missing required secrets in prod: {', '.join(missing)}{hint}")
            if len(self.session_secret.get_secret_value()) < 32:
                raise ValueError("SESSION_SECRET must be at least 32 characters in prod")
            if not self.public_base_url.startswith("https://"):
                raise ValueError("PUBLIC_BASE_URL must be https in prod")
            for origin in self.allowed_origins.split(","):
                if origin.strip() and not origin.strip().startswith("https://"):
                    raise ValueError("ALLOWED_ORIGINS must all be https in prod")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
