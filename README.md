# py-matrix

Python 组件库，支持 Python 3.9 及以上版本。

## 使用方式

```bash
python -m pip install "git+https://github.com/ao9911/py-matrix.git"
```

- [log](log/README.md) 提供 JSON 日志和 Trace ID 上下文，基础安装即可使用。
- [transport](transport/README.md) 提供 FastAPI 服务端、异步 HTTP 客户端和 gRPC。按需安装 `http` 或 `grpc`。

```bash
python -m pip install "py-matrix[http] @ git+https://github.com/ao9911/py-matrix.git"
```
