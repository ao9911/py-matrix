# py_matrix.log

```python
from py_matrix import log

log.init(log.Config(
    log_path="./logs",
    app_name="api",
    debug=True,
    multi_file=True,
))

log.info("订单号=", 42)
log.ctx_infof("req-123", "处理订单 %d", 42)
```

第二条日志的输出示例

```json
{"level":"info","event_time":"1797842400","msg":"处理订单 42","trace_id":"req-123"}
```

## 配置与级别

直接调用时，所有级别都写到标准输出，不附加调用栈。调用 `log.init(log.Config())` 后，默认关闭 `debug`，从 `warn` 开始附加 `stacktrace`。重复调用 `init` 会替换配置并关闭原来的文件。

| 配置项 | 默认值 | 作用 |
| --- | --- | --- |
| `log_path` | `""` | 留空只写标准输出。设置后自动创建目录，同时写文件 |
| `app_name` | `""` | 文件名前缀，例如 `api`。目录请通过 `log_path` 指定 |
| `debug` | `False` | 允许输出调试日志 |
| `multi_file` | `False` | 默认合写到 `api.log`。开启后每条日志只写入对应级别的文件 |

| 普通调用 | 格式化调用 | 直接指定 Trace ID | 示例文件名 |
| --- | --- | --- | --- |
| `debug` | `debugf` | `ctx_debug`、`ctx_debugf` | `api_debug.log` |
| `info` | `infof` | `ctx_info`、`ctx_infof` | `api_info.log` |
| `warn` | `warnf` | `ctx_warn`、`ctx_warnf` | `api_warn.log` |
| `error` | `errorf` | `ctx_error`、`ctx_errorf` | `api_error.log` |
| `fatal` | `fatalf` | — | `api_fatal.log` |

## Trace ID

`ctx_*` 的第一个参数是本条日志使用的 Trace ID。需要让同一请求中的多条日志自动带上 ID 时，可以设置当前上下文，并在请求结束时恢复。

```python
from py_matrix import log

token = log.with_trace_id("req-123")
try:
    log.info("请求开始")
    log.ctx_info("child-456", "子任务")
    log.info("请求结束")  # 仍携带 req-123
finally:
    log.reset_trace_id(token)
```

`log.from_context()` 返回 `(trace_id, True)`，未设置时返回 `(None, False)`。

## 文件轮转

单个日志文件上限为 100 MiB。下一条日志会使文件超限时，先将原文件压缩成带 UTC 时间戳的备份，例如 `api-2026-12-21T08-00-00.000.log.gz`。首次写入和轮转时清理备份，每个文件最多保留最近 7 天内的 30 份备份。请避免多个进程同时写同一文件。
