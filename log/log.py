"""JSON logging compatible with go-matrix/log."""

import gzip
import json
import os
import re
import shutil
import sys
import time
import traceback
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import partial
from logging import CRITICAL, DEBUG, ERROR, INFO, WARNING, Logger, StreamHandler
from logging.handlers import BaseRotatingHandler
from pathlib import Path
from threading import RLock
from typing import Optional


@dataclass
class Config:
    log_path: str = ""
    app_name: str = ""
    debug: bool = False
    multi_file: bool = False


_LEVELS = {
    DEBUG: "debug",
    INFO: "info",
    WARNING: "warn",
    ERROR: "error",
    CRITICAL: "fatal",
}
_MAX_BYTES = 100 * 1024 * 1024
_STAMP = "%Y-%m-%dT%H-%M-%S.%f"
_trace_id: ContextVar[Optional[str]] = ContextVar("trace_id", default=None)
_logger: Optional[Logger] = None
_lock = RLock()


class _FileHandler(BaseRotatingHandler):
    def _open(self):
        path = Path(self.baseFilename)
        prefix = path.name.removesuffix(".log") + "-"
        pattern = re.compile(
            re.escape(prefix) + r"\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d\.\d{3}\.log\.gz"
        )
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime(_STAMP)[:-3]
        backups = (
            p for p in path.parent.iterdir() if pattern.fullmatch(p.name) and p.is_file()
        )
        for index, backup in enumerate(sorted(backups, reverse=True)):
            if index >= 30 or backup.name < prefix + cutoff:
                backup.unlink()
        return super()._open()

    def shouldRollover(self, record):
        length = len(record.msg.encode("utf-8")) + len(os.linesep)
        if length > _MAX_BYTES:
            raise ValueError("log entry exceeds maximum file size")
        if self.stream is None:
            self.stream = self._open()
        return self.stream.tell() + length > _MAX_BYTES

    def doRollover(self):
        self.stream.close()
        self.stream = None
        path = Path(self.baseFilename)
        name = path.name.removesuffix(".log")
        now = datetime.now(timezone.utc)
        while True:
            stamp = now.strftime(_STAMP)[:-3]
            backup = path.with_name(f"{name}-{stamp}.log.gz")
            if not backup.exists():
                break
            now += timedelta(milliseconds=1)
        with path.open("rb") as src, gzip.open(backup, "xb") as dst:
            shutil.copyfileobj(src, dst)
        path.unlink()


def init(config: Config) -> None:
    global _logger
    logger = Logger(__name__, DEBUG if config.debug else INFO)
    logger.addHandler(StreamHandler(sys.stdout))
    if config.log_path:
        if Path(config.app_name).name != config.app_name:
            raise ValueError("app_name must be a single filename")
        directory = Path(config.log_path)
        directory.mkdir(parents=True, exist_ok=True)
        levels = _LEVELS.items() if config.multi_file else [(None, "")]
        for level, name in levels:
            suffix = f"_{name}" if name else ""
            path = directory / f"{config.app_name}{suffix}.log"
            handler = _FileHandler(path, "a", encoding="utf-8", delay=True)
            if level is not None:
                handler.addFilter(lambda record, level=level: record.levelno == level)
            logger.addHandler(handler)

    with _lock:
        if _logger is not None:
            for handler in _logger.handlers:
                handler.close()
        _logger = logger


def with_trace_id(trace_id: str) -> Token:
    return _trace_id.set(trace_id)


def from_context() -> tuple[Optional[str], bool]:
    trace_id = _trace_id.get()
    return trace_id, trace_id is not None


def reset_trace_id(token: Token) -> None:
    _trace_id.reset(token)


def _message(args, fmt):
    if fmt is not None:
        if not args:
            return fmt
        # Preserve %% while accepting the Go project's %v and %+v placeholders.
        fmt = re.sub(r"%%|%\+?v", lambda m: "%%" if m[0] == "%%" else "%s", fmt)
        return fmt % args

    # fmt.Sprint inserts spaces only between adjacent non-string arguments.
    parts = []
    for i, arg in enumerate(args):
        if i and not isinstance(args[i - 1], str) and not isinstance(arg, str):
            parts.append(" ")
        parts.append(str(arg))
    return "".join(parts)


def _write(level, trace_id, args, fmt=None):
    if _logger is not None and level < _logger.level:
        return
    entry = {
        "level": _LEVELS[level],
        "event_time": str(int(time.time())),
        "msg": _message(args, fmt),
    }
    if trace_id is not None:
        entry["trace_id"] = trace_id
    if _logger is not None and level >= WARNING:
        entry["stacktrace"] = "\n".join(
            f"{frame.name}\n\t{frame.filename}:{frame.lineno}"
            for frame in reversed(traceback.extract_stack()[:-2])
        )
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    with _lock:
        if _logger is None:
            print(line, flush=True)
        else:
            _logger.log(level, line)
    if level == CRITICAL:
        raise SystemExit(1)


def _log(level, *args):
    _write(level, _trace_id.get(), args)


def _logf(level, msg: str, *args):
    _write(level, _trace_id.get(), args, msg)


def _ctx_log(level, trace_id: str, *args):
    _write(level, trace_id, args)


def _ctx_logf(level, trace_id: str, msg: str, *args):
    _write(level, trace_id, args, msg)


debug, debugf = partial(_log, DEBUG), partial(_logf, DEBUG)
info, infof = partial(_log, INFO), partial(_logf, INFO)
warn, warnf = partial(_log, WARNING), partial(_logf, WARNING)
error, errorf = partial(_log, ERROR), partial(_logf, ERROR)
fatal, fatalf = partial(_log, CRITICAL), partial(_logf, CRITICAL)

ctx_debug, ctx_debugf = partial(_ctx_log, DEBUG), partial(_ctx_logf, DEBUG)
ctx_info, ctx_infof = partial(_ctx_log, INFO), partial(_ctx_logf, INFO)
ctx_warn, ctx_warnf = partial(_ctx_log, WARNING), partial(_ctx_logf, WARNING)
ctx_error, ctx_errorf = partial(_ctx_log, ERROR), partial(_ctx_logf, ERROR)
