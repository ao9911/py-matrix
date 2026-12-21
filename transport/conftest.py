from importlib.util import find_spec

collect_ignore = []
if find_spec("grpc_health") is None or find_spec("grpc_reflection") is None:
    collect_ignore.append("grpc")
if not all(find_spec(name) for name in ("fastapi", "hypercorn", "httpx")):
    collect_ignore.append("httpclient")
