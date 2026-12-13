"""Polite HTTP client and raw payload container for ETL extraction."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from shotlab.settings import IngestConfig


def sha256_bytes(data: bytes) -> str:
    """Return hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class RawPayload:
    """Untouched raw payload plus extraction metadata."""

    source: str
    url: str
    season: int
    entity_id: str
    content_type: str  # "json" | "csv"
    data: bytes
    fetched_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    content_hash: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "content_hash", sha256_bytes(self.data))


class PoliteHttpClient:
    """Rate-limited, retrying httpx wrapper for upstream extraction."""

    def __init__(self, cfg: IngestConfig, client: httpx.Client | None = None) -> None:
        self.cfg = cfg
        self._last_request_ts = 0.0
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=cfg.timeout_seconds,
            headers={"User-Agent": cfg.user_agent},
            follow_redirects=True,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _pace(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.cfg.min_delay_seconds:
            time.sleep(self.cfg.min_delay_seconds - elapsed)
        self._last_request_ts = time.monotonic()

    def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        allow_404: bool = False,
    ) -> httpx.Response:
        """GET a URL with rate limiting and exponential backoff retries."""

        @retry(
            retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
            stop=stop_after_attempt(self.cfg.max_retries),
            wait=wait_exponential(multiplier=1, min=1, max=16),
            reraise=True,
        )
        def _do_get() -> httpx.Response:
            self._pace()
            resp = self._client.get(url, headers=headers)
            if allow_404 and resp.status_code == 404:
                return resp
            resp.raise_for_status()
            return resp

        return _do_get()
