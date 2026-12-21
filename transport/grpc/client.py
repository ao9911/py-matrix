"""gRPC channel with per-call deadlines and a channel-wide circuit breaker."""

from dataclasses import dataclass, field, fields
from time import monotonic
from typing import Callable, Optional

import grpc

from py_matrix import log


@dataclass
class CircuitBreaker:
    counter_reset_interval: float = 60
    threshold: int = 3
    open_timeout: float = 20
    half_open_max_successes: int = 10

    def __post_init__(self):
        for option in fields(self):
            if getattr(self, option.name) <= 0:
                setattr(self, option.name, option.default)


@dataclass
class ClientConfig:
    addr: str
    load_balancing: str = '{"loadBalancingConfig":[{"round_robin":{}}]}'
    request_timeout: float = 1
    circuit_breaker: CircuitBreaker = field(default_factory=CircuitBreaker)

    def __post_init__(self):
        if not self.addr:
            raise ValueError("gRPC client address is required")
        if not self.load_balancing:
            self.load_balancing = ClientConfig.load_balancing
        if self.request_timeout <= 0:
            self.request_timeout = ClientConfig.request_timeout


class UnaryClientInterceptor(grpc.aio.UnaryUnaryClientInterceptor):
    def __init__(self, config: ClientConfig, handler: Optional[Callable] = None):
        self._timeout = config.request_timeout
        self._breaker = config.circuit_breaker
        self._handler = handler
        self._state = "closed"
        self._since = monotonic()
        self._count = 0

    def _transition(self, state):
        log.infof("state changed from %s to %s", self._state, state)
        self._state = state
        self._since = monotonic()
        self._count = 0

    def _record(self, success):
        cb = self._breaker
        if self._state == "half-open":
            self._count += 1
            if not success:
                self._transition("open")
            elif self._count >= cb.half_open_max_successes:
                self._transition("closed")
        elif not success:
            now = monotonic()
            elapsed = now - self._since
            if elapsed >= cb.counter_reset_interval:
                self._since = now - elapsed % cb.counter_reset_interval
                self._count = 0
            self._count += 1
            if self._count >= cb.threshold:
                self._transition("open")

    async def intercept_unary_unary(self, continuation, client_call_details, request):
        details = client_call_details
        if self._state == "open":
            if monotonic() - self._since < self._breaker.open_timeout:
                method = details.method.decode()
                if self._handler is not None:
                    self._handler(method, request)
                else:
                    log.infof("[Client] Circuit breaker is open for method %s", method)
                raise grpc.aio.AioRpcError(
                    grpc.StatusCode.UNAVAILABLE, None, None, "circuit breaker is open"
                )
            self._transition("half-open")

        timeout = self._timeout
        if details.timeout is not None:
            timeout = min(timeout, details.timeout)
        state = self._state
        success = False
        try:
            call = await continuation(details._replace(timeout=timeout), request)
            await call
            success = True
            return call
        finally:
            # Calls already in flight must not close a newly opened circuit.
            if state == self._state:
                self._record(success)


def new_rpc_client(config: ClientConfig) -> grpc.aio.Channel:
    return grpc.aio.insecure_channel(
        config.addr,
        options=(
            ("grpc.service_config", config.load_balancing),
            ("grpc.keepalive_time_ms", 10_000),
            ("grpc.keepalive_timeout_ms", 500),
            ("grpc.keepalive_permit_without_calls", 1),
        ),
        interceptors=[UnaryClientInterceptor(config)],
    )
