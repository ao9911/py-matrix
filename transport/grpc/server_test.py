from unittest import IsolatedAsyncioTestCase

from grpc_health.v1 import health_pb2, health_pb2_grpc

from . import ClientConfig, Server, ServerConfig, TracingInterceptor, new_rpc_client


class TestServer(IsolatedAsyncioTestCase):
    def test_server_defaults(self):
        config = ServerConfig()
        assert config.network == "tcp"
        assert config.addr == "0.0.0.0:9000"
        assert config.timeout == 1

    async def test_start_and_stop(self):
        server = Server(ServerConfig(addr="127.0.0.1:0")).use(TracingInterceptor())
        raw = server.server()
        port = await server.start()
        self.addAsyncCleanup(server.stop)
        assert server.server() is raw
        async with new_rpc_client(ClientConfig(f"127.0.0.1:{port}")) as channel:
            stub = health_pb2_grpc.HealthStub(channel)
            result = await stub.Check(health_pb2.HealthCheckRequest())
            assert result.status == health_pb2.HealthCheckResponse.SERVING

    async def test_invalid_network(self):
        server = Server(ServerConfig(network="bad-network"))
        with self.assertRaises(ValueError):
            await server.start()
