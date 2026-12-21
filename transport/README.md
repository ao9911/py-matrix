# py_matrix.transport

在仓库根目录安装。只用 FastAPI 时选 `http`，只用 gRPC 时选 `grpc`。时间参数均以秒为单位，支持小数。

```bash
python -m pip install -e ".[http]"
python -m pip install -e ".[http,grpc]" pytest
python -m pytest -q
```

## FastAPI

以下示例在本机启动服务，请求一次健康检查后关闭。把客户端放在 FastAPI 的 `lifespan` 里，所有路由可通过 `request.app.state.client` 复用连接池。

```python
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from py_matrix import log
from py_matrix.transport import httpclient, httpserver


@asynccontextmanager
async def lifespan(app):
    async with httpclient.HttpClient(httpclient.Config(timeout=2)) as client:
        app.state.client = client
        yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    log.info("健康检查")
    return {"status": "ok"}


async def main():
    port = await httpserver.run(httpserver.Config(handler=app, addr="127.0.0.1:0"))
    try:
        print(await app.state.client.get(f"http://127.0.0.1:{port}/health"))
    finally:
        await httpserver.stop()


if __name__ == "__main__":
    asyncio.run(main())
```

将示例保存为 `main.py` 后，也可以用 `python -m hypercorn main:app` 持续运行应用。已有 ASGI 启动命令时直接加载 `app`，由该命令管理监听和关闭。

`await httpserver.run(config)` 等待应用启动并开始监听，返回实际端口，服务在当前事件循环中后台运行。同一时间只能启动一个实例。`await httpserver.stop()` 等待请求收尾和应用关闭。

| `httpserver.Config` | 默认值 | 说明 |
| --- | --- | --- |
| `handler` | 必填 | FastAPI 实例或其他 ASGI 应用 |
| `addr` | `127.0.0.1:8000` | TCP 监听地址，端口 `0` 由系统分配 |
| `read_timeout` | `0` | Hypercorn 单次网络读取超时，0 表示不限制 |
| `write_timeout` | `0` | HTTP 响应单次 ASGI `send` 超时，0 表示不限制 |

## HTTP 客户端

```python
from py_matrix.transport import httpclient


async def create_order(url, token):
    headers = {"Authorization": f"Bearer {token}"}
    async with httpclient.HttpClient() as client:
        return await client.post(url, headers=headers, param={"id": 42})
```

| 方法 | 用法 |
| --- | --- |
| `get(url, headers=None)` | 查询参数放在 URL 中 |
| `post`、`put`、`patch` | 参数顺序为 `url, content_type, headers, param`。默认 `MIME_JSON`，`MIME_POST_FORM` 接收字典或已编码的表单字符串 |
| `delete` | 参数顺序同上，按 Go 版本的行为忽略 `param`，不发送请求体 |
| `do(request)` | 接收原生 `httpx.Request`，使用相同的超时、重试和 JSON 解码逻辑 |

所有请求都要 `await`。成功返回解码后的 JSON，204 和 205 返回 `None`。4xx 的 JSON 交给调用方处理。连接错误、超时、5xx 和 JSON 解码失败会按配置重试，耗尽后抛出最后一次异常。客户端支持 HTTP/2 协商，默认校验 TLS 证书。手动创建的客户端用完后调用 `await client.aclose()`。

| `httpclient.Config` | 默认值 | 说明 |
| --- | --- | --- |
| `dial`、`timeout` | 各 5 | 建连超时、每次尝试的总超时 |
| `keep_alive` | 5 | 空闲连接保留时间 |
| `max_conns`、`max_idle` | 100、20 | HTTPX 连接池的总连接数和空闲连接数上限 |
| `retry_count` | 0 | 额外重试次数，也可用 `client.set_retry_count(2)` 修改 |
| `backoff_interval` | 0 | 首次重试立即执行，后续每次等待该间隔。可用 `client.set_retrier(lambda i: 0.1 * i)` 自定义，从 `i=0` 开始 |

重试会重发请求体，流式请求会先缓存在内存中。下单等可能产生重复操作的请求，需先确认服务支持幂等处理再开启重试。

## gRPC

```python
import asyncio

from grpc_health.v1 import health_pb2, health_pb2_grpc
from py_matrix.transport import grpc


async def main():
    server = grpc.Server(grpc.ServerConfig(addr="127.0.0.1:0"))
    server.use(grpc.TracingInterceptor())
    port = await server.start()
    try:
        config = grpc.ClientConfig(addr=f"127.0.0.1:{port}")
        async with grpc.new_rpc_client(config) as channel:
            stub = health_pb2_grpc.HealthStub(channel)
            print(await stub.Check(health_pb2.HealthCheckRequest()))
    finally:
        await server.stop()


if __name__ == "__main__":
    asyncio.run(main())
```

- 在当前事件循环内创建客户端和服务端。服务端默认监听 `0.0.0.0:9000`，内置健康检查、反射和异常恢复。与 Go 版一致，gRPC 默认使用明文连接，示例仅监听本机。
- 先调用 `server.use(...)` 配置拦截器，再通过 `server.server()` 取得原生 `grpc.aio.Server` 注册业务服务。构造 `Server` 时用 `service_names` 传入需要在反射列表展示的完整业务服务名。
- `await server.start()` 后台运行并返回端口，`await server.serve()` 会等待服务退出。`await server.stop()` 默认给在途调用 20 秒收尾。服务端保留 Go 的 `timeout`、`log_flag` 字段，调用超时由客户端控制。
- 客户端默认轮询，单次一元 RPC 最长 1 秒，调用方指定更短的超时会优先生效。每个通道共享一个熔断器。默认每 60 秒清零计数，累计 3 次失败后拒绝请求 20 秒，返回 `UNAVAILABLE`。半开后累计成功 10 次恢复，失败则重新熔断。通过 `ClientConfig(circuit_breaker=grpc.CircuitBreaker(...), addr=...)` 调整。
- HTTP 请求和启用 `TracingInterceptor` 的一元 RPC 使用 OpenTelemetry API 创建 span。跟踪数据的导出由应用配置。
