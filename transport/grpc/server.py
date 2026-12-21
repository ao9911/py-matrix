"""gRPC server with health checks, reflection and exception recovery."""

import inspect
from contextlib import contextmanager
from dataclasses import dataclass, fields
from typing import Optional

import grpc
from grpc.experimental import wrap_server_method_handler
from grpc_health.v1 import health, health_pb2_grpc
from grpc_reflection.v1alpha import reflection
from opentelemetry import trace

from py_matrix import log

_tracer = trace.get_tracer(__name__)


@dataclass
class ServerConfig:
    network: str = "tcp"
    addr: str = "0.0.0.0:9000"
    timeout: float = 1
    idle_timeout: float = 60
    max_life_time: float = 7200
    force_close_wait: float = 20
    keep_alive_interval: float = 60
    keep_alive_timeout: float = 20
    log_flag: int = 0

    def __post_init__(self):
        for option in fields(self):
            value = getattr(self, option.name)
            if value == "" or (option.type is float and value <= 0):
                setattr(self, option.name, option.default)


class TracingInterceptor(grpc.aio.ServerInterceptor):
    async def intercept_service(self, continuation, handler_call_details):
        handler = await continuation(handler_call_details)
        if handler is None or handler.unary_unary is None:
            return handler
        method = handler_call_details.method
        span = _tracer.start_as_current_span(
            f"gRPC-{method}", kind=trace.SpanKind.SERVER, attributes={"grpc.method": method}
        )
        return handler._replace(unary_unary=span(handler.unary_unary))


@contextmanager
def _recover_sync(context):
    try:
        yield
    except grpc.aio.AbortError:
        raise
    except Exception as exc:
        log.error("grpc server panic recovered: ", exc)
        context.abort(grpc.StatusCode.INTERNAL, "internal server error")


class _RecoveryInterceptor(grpc.aio.ServerInterceptor):
    async def intercept_service(self, continuation, handler_call_details):
        handler = await continuation(handler_call_details)
        if handler is None:
            return None

        def wrap(method):
            async def recover(request, context):
                try:
                    result = method(request, context)
                    if inspect.isasyncgen(result):
                        async for message in result:
                            await context.write(message)
                    else:
                        return await result
                except grpc.aio.AbortError:
                    raise
                except Exception as exc:
                    log.error("grpc server panic recovered: ", exc)
                    await context.abort(grpc.StatusCode.INTERNAL, "internal server error")

            if inspect.iscoroutinefunction(method) or inspect.isasyncgenfunction(method):
                return recover

            # Keep synchronous handlers on gRPC's worker pool.
            def unary(request, context):
                with _recover_sync(context):
                    return method(request, context)

            def stream(request, context):
                with _recover_sync(context):
                    yield from method(request, context)

            return stream if handler.response_streaming else unary

        return wrap_server_method_handler(wrap, handler)


class Server:
    def __init__(self, config: Optional[ServerConfig] = None, *, options=(), service_names=()):
        self.conf = config or ServerConfig()
        self._options = options
        self._service_names = service_names
        self._interceptors = [_RecoveryInterceptor()]
        self._server = None
        self.health = health.aio.HealthServicer()

    def use(self, *interceptors: grpc.aio.ServerInterceptor):
        if self._server is not None:
            raise RuntimeError("call use() before server() or start()")
        self._interceptors.extend(interceptors)
        return self

    def server(self) -> grpc.aio.Server:
        if self._server is None:
            c = self.conf
            options = (
                ("grpc.max_connection_idle_ms", int(c.idle_timeout * 1000)),
                ("grpc.max_connection_age_ms", int(c.max_life_time * 1000)),
                ("grpc.max_connection_age_grace_ms", int(c.force_close_wait * 1000)),
                ("grpc.keepalive_time_ms", int(c.keep_alive_interval * 1000)),
                ("grpc.keepalive_timeout_ms", int(c.keep_alive_timeout * 1000)),
                ("grpc.http2.min_ping_interval_without_data_ms", 5000),
                ("grpc.keepalive_permit_without_calls", 1),
                *self._options,
            )
            server = grpc.aio.server(options=options, interceptors=self._interceptors)
            health_pb2_grpc.add_HealthServicer_to_server(self.health, server)
            names = (health.SERVICE_NAME, reflection.SERVICE_NAME, *self._service_names)
            reflection.enable_server_reflection(names, server)
            self._server = server
        return self._server

    async def start(self) -> int:
        addr = self.conf.addr
        if self.conf.network == "unix":
            addr = f"unix:{addr}"
        elif self.conf.network != "tcp":
            raise ValueError(f"unsupported gRPC network: {self.conf.network}")
        server = self.server()
        port = server.add_insecure_port(addr)
        await server.start()
        log.infof("grpc server listening at %s (port %d)", addr, port)
        return port

    async def serve(self) -> None:
        await self.start()
        try:
            await self.server().wait_for_termination()
        finally:
            await self.stop()

    async def stop(self) -> None:
        if self._server is not None:
            await self.health.enter_graceful_shutdown()
            await self._server.stop(self.conf.force_close_wait)
