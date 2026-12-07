"""Application settings, loaded from environment variables and `.env`."""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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
    # Max QR tokens one store may issue per rolling hour (caps damage from a leaked key).
    qr_issue_limit_per_hour: int = 120
    session_ttl_days: int = 60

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
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
