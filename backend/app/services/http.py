"""A polite HTTP client for public APIs: generic User-Agent, timeouts, per-host spacing, retries,
and a small in-memory TTL cache for JSON/text responses."""

from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.core.errors import NotFoundError, UpstreamError

log = logging.getLogger(__name__)


class PoliteClient:
    def __init__(self, *, min_interval: float | None = None, cache_ttl: int | None = None, max_cache_entries: int = 256):
        s = get_settings()
        self.min_interval = s.http_min_interval_seconds if min_interval is None else min_interval
        self.cache_ttl = s.http_cache_ttl_seconds if cache_ttl is None else cache_ttl
        self._client = httpx.Client(
            headers={"User-Agent": s.http_user_agent, "Accept": "application/json, */*;q=0.5"},
            timeout=s.http_timeout_seconds,
            follow_redirects=True,
        )
        self._last: dict[str, float] = {}
        self._cache: dict[str, tuple[float, object]] = {}
        self._max = max_cache_entries
        self._lock = threading.Lock()

    def _wait(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            ready = self._last.get(host, 0.0) + self.min_interval
            self._last[host] = max(now, ready)
        delay = ready - now
        if delay > 0:
            time.sleep(delay)

    def _request(self, url: str, params: dict | None, max_bytes: int | None = None) -> httpx.Response:
        host = urlparse(url).netloc
        last_exc: Exception | None = None
        for attempt in range(4):
            self._wait(host)
            try:
                resp = self._client.get(url, params=params)
            except httpx.HTTPError as exc:
                last_exc = exc
                time.sleep(1.0 * (attempt + 1))
                continue
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                retry_after = resp.headers.get("Retry-After", "")
                time.sleep(min(float(retry_after) if retry_after.isdigit() else 2.0 ** (attempt + 1), 15.0))
                continue
            if resp.status_code == 404:
                raise NotFoundError(f"Not found at {host}")
            if resp.status_code >= 400:
                raise UpstreamError(f"{host} returned HTTP {resp.status_code}")
            if max_bytes and len(resp.content) > max_bytes:
                raise UpstreamError(f"Response from {host} exceeds {max_bytes} bytes")
            return resp
        raise UpstreamError(f"{host} is unreachable: {type(last_exc).__name__ if last_exc else 'error'}")

    def _cached(self, key: str) -> object | None:
        hit = self._cache.get(key)
        if hit and time.monotonic() - hit[0] < self.cache_ttl:
            return hit[1]
        return None

    def _store(self, key: str, value: object) -> None:
        with self._lock:
            if len(self._cache) >= self._max:
                self._cache.pop(min(self._cache, key=lambda k: self._cache[k][0]))
            self._cache[key] = (time.monotonic(), value)

    def get_json(self, url: str, params: dict | None = None) -> dict:
        key = f"json:{url}:{sorted((params or {}).items())}"
        cached = self._cached(key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        resp = self._request(url, params)
        try:
            data = resp.json()
        except ValueError as exc:
            raise UpstreamError("Upstream returned invalid JSON") from exc
        self._store(key, data)
        return data

    def get_text(self, url: str, params: dict | None = None) -> str:
        key = f"text:{url}:{sorted((params or {}).items())}"
        cached = self._cached(key)
        if cached is not None:
            return cached  # type: ignore[return-value]
        text = self._request(url, params).text
        self._store(key, text)
        return text

    def get_bytes(self, url: str, max_bytes: int) -> bytes:
        """Binary download (not cached: PDFs are large)."""
        return self._request(url, None, max_bytes).content


_client: PoliteClient | None = None


def get_http() -> PoliteClient:
    global _client
    if _client is None:
        _client = PoliteClient()
    return _client
