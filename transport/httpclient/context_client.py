"""Async JSON client compatible with go-matrix/transport/httpclient."""

import asyncio
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from functools import partialmethod
from json import JSONDecodeError
from typing import Callable, Optional

import httpx
from opentelemetry import trace

from .mime import MIME_JSON, MIME_POST_FORM

_tracer = trace.get_tracer(__name__)


@dataclass
class Config:
    dial: float = 5
    timeout: float = 5
    keep_alive: float = 5
    max_conns: int = 100
    max_idle: int = 20
    backoff_interval: float = 0
    retry_count: int = 0


class HttpClient(AbstractAsyncContextManager):
    def __init__(self, config: Optional[Config] = None):
        c = self.conf = config or Config()
        self.set_retry_count(c.retry_count)
        self.set_retrier(lambda retry: c.backoff_interval if retry else 0)
        self._client = httpx.AsyncClient(
            http2=True,
            follow_redirects=True,
            timeout=httpx.Timeout(c.timeout, connect=c.dial or c.timeout),
            limits=httpx.Limits(
                max_connections=c.max_conns or None,
                max_keepalive_connections=c.max_idle or None,
                keepalive_expiry=c.keep_alive or None,
            ),
        )

    async def __aexit__(self, *exc):
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def set_retry_count(self, count: int) -> None:
        if count < 0:
            raise ValueError("retry_count must be non-negative")
        self._retry_count = count

    def set_retrier(self, retrier: Callable[[int], float]) -> None:
        self._retrier = retrier

    async def get(self, url: str, headers=None):
        return await self.do(httpx.Request("GET", url, headers=headers))

    async def _send(self, method, url, content_type=MIME_JSON, headers=None, param=None):
        headers = httpx.Headers(headers)
        headers["Content-Type"] = content_type
        mime = content_type.partition(";")[0].strip().lower()
        if method == "DELETE":
            body = {}
        elif mime == MIME_JSON:
            body = {"json": param} if param is not None else {"content": b"null"}
        elif mime == MIME_POST_FORM and isinstance(param, dict):
            body = {"data": param}
        else:
            body = {"content": param}
        return await self.do(httpx.Request(method, url, headers=headers, **body))

    post = partialmethod(_send, "POST")
    put = partialmethod(_send, "PUT")
    patch = partialmethod(_send, "PATCH")
    delete = partialmethod(_send, "DELETE")

    async def do(self, request: httpx.Request):
        retries = self._retry_count
        if retries:
            await request.aread()  # Buffer a one-shot stream before replaying it.
        attrs = {"http.request.method": request.method, "server.address": request.url.host}
        with _tracer.start_as_current_span(
            f"httpclient {request.method.title()}", kind=trace.SpanKind.CLIENT, attributes=attrs
        ) as span:
            for attempt in range(retries + 1):
                try:
                    response = await asyncio.wait_for(self._client.send(request), self.conf.timeout)
                    span.set_attribute("http.response.status_code", response.status_code)
                    if response.is_server_error:
                        response.raise_for_status()
                    if response.status_code in (204, 205):
                        return None
                    return response.json()
                except (httpx.HTTPError, asyncio.TimeoutError, JSONDecodeError, UnicodeDecodeError):
                    if attempt == retries:
                        raise
                    await asyncio.sleep(self._retrier(attempt))
