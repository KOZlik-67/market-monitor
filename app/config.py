from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore",
        hide_input_in_errors=True,
    )

    bot_token: SecretStr = SecretStr("")
    database_url: SecretStr = SecretStr("sqlite+aiosqlite:///market_monitor.db")
    market_source: Literal["demo", "avito", "feed"] = "demo"
    avito_api_key: SecretStr = SecretStr("")
    avito_max_pages: int = Field(default=1, ge=1, le=10)
    feed_url: str = ""
    proxy_urls: list[SecretStr] = Field(default_factory=list)
    monitor_interval_seconds: int = Field(default=60, ge=5)
    request_timeout_seconds: float = Field(default=20, gt=0, le=120)
    request_jitter_seconds: float = Field(default=2, ge=0, le=30)
    max_concurrent_fetches: int = Field(default=3, ge=1, le=10)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @model_validator(mode="after")
    def check_configuration(self) -> Self:
        if make_url(self.database_url.get_secret_value()).drivername not in {
            "sqlite+aiosqlite", "postgresql+asyncpg",
        }:
            raise ValueError("DATABASE_URL requires sqlite+aiosqlite or postgresql+asyncpg")
        if self.market_source == "avito" and not self.avito_api_key.get_secret_value():
            raise ValueError("AVITO_API_KEY is required for MARKET_SOURCE=avito")
        if self.market_source == "feed":
            url = urlsplit(self.feed_url)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("FEED_URL requires an HTTPS URL without embedded credentials")
        for proxy in self.proxy_urls:
            url = urlsplit(proxy.get_secret_value())
            if url.scheme not in {"http", "https", "socks5", "socks5h"} or not url.hostname:
                raise ValueError("Invalid address in PROXY_URLS")
        return self
