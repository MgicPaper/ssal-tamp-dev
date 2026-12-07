"""Application settings, loaded from environment variables and `.env`."""

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")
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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["dev", "test", "prod"] = "dev"

    # mysql+aiomysql://user:pass@host:3306/db?charset=utf8mb4
    database_url: str = "mysql+aiomysql://ssal:ssal@127.0.0.1:3306/ssal_tamp?charset=utf8mb4"

    kakao_rest_api_key: SecretStr = SecretStr("")
    kakao_client_secret: SecretStr = SecretStr("")
    kakao_redirect_uri: str = "http://localhost:8000/api/auth/kakao/callback"

    session_secret: SecretStr = SecretStr("")
    public_base_url: str = "http://localhost:5173"

    qr_token_ttl_seconds: int = 300
    session_ttl_days: int = Field(default=60, ge=1)

    # Max QR tokens one store may issue per rolling hour (caps damage from a leaked key).
    qr_issue_limit_per_hour: int = 120

    # Extra origins accepted by the CSRF Origin check, comma-separated
    # (e.g. "http://127.0.0.1:5173"). PUBLIC_BASE_URL's origin is always accepted, and in
    # dev http://localhost:5173 / http://127.0.0.1:5173 are too.
    allowed_origins: str = ""

    # POST /api/auth/dev/login (log in as any kakao_id without Kakao). Only registered when
    # APP_ENV=dev AND this is true.
    dev_login_enabled: bool = False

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
        return self.app_env == "dev" and self.dev_login_enabled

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
                raise ValueError(f"missing required secrets in prod: {', '.join(missing)}")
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
