"""Run a FastAPI or other ASGI application on the current event loop."""

import asyncio
from dataclasses import dataclass
from typing import Optional

from hypercorn.app_wrappers import ASGIWrapper
from hypercorn.asyncio.run import worker_serve
from hypercorn.config import Config as HypercornConfig
from starlette.types import ASGIApp

from py_matrix import log


@dataclass
class Config:
    handler: ASGIApp
    addr: str = "127.0.0.1:8000"
    read_timeout: float = 0
    write_timeout: float = 0


_server: Optional[tuple[asyncio.Task, asyncio.Event]] = None


async def run(config: Config) -> int:
    """Start in the background, returning the bound TCP port after ASGI startup."""
    global _server
    if _server is not None:
        raise RuntimeError("HTTP server already running")
    _, sep, port = config.addr.rpartition(":")
    if not sep or not port.isdecimal() or config.addr.startswith(("unix:", "fd://")):
        raise ValueError("addr must be a TCP host:port")
    if config.read_timeout < 0 or config.write_timeout < 0:
        raise ValueError("HTTP timeouts must be non-negative")

    async def app(scope, receive, send):
        async def timed_send(message):
            await asyncio.wait_for(send(message), config.write_timeout)

        timed = scope["type"] == "http" and config.write_timeout > 0
        await config.handler(scope, receive, timed_send if timed else send)

    options = HypercornConfig()
    options.bind = [config.addr]
    options.read_timeout = config.read_timeout or None
    options.loglevel = "WARNING"
    sockets = options.create_sockets()
    listener = sockets.insecure_sockets[0]
    address = listener.getsockname()
    ready = asyncio.Event()
    shutdown = asyncio.Event()

    async def shutdown_trigger():
        # Hypercorn starts the shutdown watcher once it is accepting connections.
        ready.set()
        await shutdown.wait()

    async def serve():
        # The ASGI lifespan can fail before Hypercorn takes ownership of the socket.
        with listener:
            await worker_serve(
                ASGIWrapper(app), options, sockets=sockets, shutdown_trigger=shutdown_trigger
            )

    task = asyncio.create_task(serve())
    _server = task, shutdown
    task.add_done_callback(lambda _: ready.set())
    try:
        await ready.wait()
    except asyncio.CancelledError:
        await stop()
        raise
    if task.done():
        await stop()
        raise RuntimeError("HTTP server stopped during startup")
    log.info("http server listening at ", address)
    return address[1]


async def stop() -> None:
    """Drain requests and wait for ASGI shutdown."""
    global _server
    if _server is None:
        return
    task, shutdown = _server
    shutdown.set()
    try:
        await task
    finally:
        _server = None
