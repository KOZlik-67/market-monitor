import asyncio
import json
import logging
import random
import time
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.config import Settings
from app.sources.listing import Listing, https_host

logger = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 5_000_000


class SourceError(Exception):
    pass


def retry_delay(value: str | None, fallback: int) -> float:
    if value:
        try:
            if value.isascii() and value.isdigit() and len(value) < 12:
                return max(1, int(value))
            until = parsedate_to_datetime(value)
            if until.tzinfo is None:
                until = until.replace(tzinfo=timezone.utc)
            return max(1, (until - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return fallback


class Transport:
    def __init__(self, settings: Settings, stack: AsyncExitStack):
        self.settings = settings
        self.stack = stack
        self.clients = []
        self.cooldown: dict[str, float] = {}
        self.slots = asyncio.Semaphore(settings.max_concurrent_fetches)

    async def open(self):
        proxies = [proxy.get_secret_value() for proxy in self.settings.proxy_urls] or [None]
        for proxy in proxies:
            self.clients.append(await self.stack.enter_async_context(httpx.AsyncClient(
                proxy=proxy, timeout=self.settings.request_timeout_seconds, trust_env=False,
                follow_redirects=False, headers={"User-Agent": "MarketMonitor/1.0", "Accept": "application/json"},
            )))

    async def get(self, url: str, *, params=None, headers=None) -> dict:
        host = https_host(url)
        async with self.slots:
            await asyncio.sleep(random.uniform(0, self.settings.request_jitter_seconds))
            if self.cooldown.get(host, 0) > time.monotonic():
                raise SourceError("source is in cooldown")
            client = random.choice(self.clients)
            try:
                async with asyncio.timeout(self.settings.request_timeout_seconds):
                    async with client.stream("GET", url, params=params, headers=headers) as response:
                        if response.status_code in {403, 429, 503}:
                            delay = retry_delay(response.headers.get("Retry-After"), 600 if response.status_code == 403 else 60)
                            self.cooldown[host] = max(self.cooldown.get(host, 0), time.monotonic() + delay)
                            logger.warning("HTTP %s from %s; cooldown %.0fs", response.status_code, host, delay)
                        response.raise_for_status()
                        chunks = bytearray()
                        async for chunk in response.aiter_bytes(chunk_size=65536):
                            chunks.extend(chunk)
                            if len(chunks) > MAX_RESPONSE_BYTES:
                                raise SourceError("source response exceeds 5 MB")
            except httpx.HTTPStatusError as exc:
                raise SourceError(f"HTTP {exc.response.status_code}") from None
            except (httpx.RequestError, TimeoutError) as exc:
                raise SourceError(type(exc).__name__) from None
        try:
            data = json.loads(chunks)
        except (ValueError, UnicodeError, RecursionError):
            raise SourceError("invalid JSON") from None
        if not isinstance(data, dict) or data.get("success") is False:
            raise SourceError("invalid source response")
        return data


class MarketSource:
    def __init__(self, settings: Settings, transport: Transport):
        self.settings = settings
        self.transport = transport
        self.name = settings.market_source

    def validate_query(self, value: str) -> bool:
        if "://" not in value:
            return bool(value) and len(value) <= 200
        host = https_host(value)
        return self.name == "avito" and host in {"avito.ru", "www.avito.ru", "m.avito.ru"}

    async def fetch(self, query: str) -> list[Listing]:
        if not self.validate_query(query):
            raise SourceError("query unavailable for this source")
        if self.name == "demo":
            from app.sources.demo import demo_listings
            return demo_listings(query)
        if self.name == "avito":
            from app.sources.avito import fetch_avito
            return await fetch_avito(self.settings, self.transport, query)

        from app.sources.feed import fetch_feed
        return await fetch_feed(self.settings, self.transport, query)
