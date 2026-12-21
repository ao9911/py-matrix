from unittest import IsolatedAsyncioTestCase

import grpc

from . import CircuitBreaker, ClientConfig, new_rpc_client


class TestClient(IsolatedAsyncioTestCase):
    async def test_new_rpc_client(self):
        config = ClientConfig(addr="127.0.0.1:8091")
        async with new_rpc_client(config) as channel:
            assert isinstance(channel, grpc.aio.Channel)

    def test_client_defaults(self):
        config = ClientConfig(addr="127.0.0.1:8092")
        assert "round_robin" in config.load_balancing
        assert config.request_timeout == 1
        assert config.circuit_breaker == CircuitBreaker(60, 3, 20, 10)
