"""Bridge-owned direct MCP definitions for administrator tenants."""

import json
import os
import re
import socket
import stat
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit


SERVER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
_cache = {}
_pending = {}
_logged = {}
_lock = threading.Lock()
PROBE_TIMEOUT = 1.5
PROBE_TTL = 20


def _read_json(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > 65536
                or info.st_uid != os.getuid() or info.st_mode & 0o077):
            return {}
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = json.loads(stream.read(65537))
        return data if isinstance(data, dict) else {}
    except (ValueError, UnicodeError):
        return {}
    finally:
        os.close(fd)


def direct_definition(definition):
    if not isinstance(definition, dict):
        return None
    def strings(value):
        return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str)
                                               for k, v in value.items())
    if definition.get("type") == "stdio":
        command, args, env = definition.get("command"), definition.get("args", []), definition.get("env", {})
        if (isinstance(command, str) and os.path.isabs(command) and isinstance(args, list)
                and all(isinstance(item, str) for item in args) and strings(env)):
            return {"command": command, "args": list(args), "env": dict(env)}
    if definition.get("type") == "http":
        url, headers = definition.get("url"), definition.get("headers", {})
        if isinstance(url, str) and url.startswith(("http://", "https://")) and strings(headers):
            return {"url": url, "headers": dict(headers)}
    return None


def _reachable(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port if parsed.port is not None else {"http": 80, "https": 443}.get(parsed.scheme)
    except ValueError:
        return False, "invalid endpoint"
    if parsed.scheme not in ("http", "https") or not host or not port:
        return False, "invalid endpoint"
    key = (host, port)
    with _lock:
        cached = _cache.get(key)
        if cached and cached[1] > time.monotonic():
            return cached[0], "TCP connection failed" if not cached[0] else ""
        pending = _pending.get(key)
        if pending is None:
            pending = threading.Event()
            _pending[key] = pending
            probe = True
        else:
            probe = False
    if not probe:
        if not pending.wait(PROBE_TIMEOUT):
            return False, "connection check timed out"
        with _lock:
            cached = _cache.get(key)
            return (cached[0], "" if cached[0] else "TCP connection failed") if cached else (False, "TCP connection failed")
    reachable = False
    try:
        with socket.create_connection(key, timeout=PROBE_TIMEOUT):
            reachable = True
    except OSError:
        pass
    finally:
        with _lock:
            _cache[key] = (reachable, time.monotonic() + PROBE_TTL)
            _pending.pop(key, None)
            pending.set()
    return reachable, "" if reachable else "TCP connection failed"


def direct_servers(tenant_id, reserved=()):
    if not str(tenant_id).isdecimal():
        return {}
    root = Path(os.environ.get("BRIDGE_TENANT_CONTROL_DIR") or Path(__file__).with_name("tenant_control"))
    try:
        grants = _read_json(root / str(tenant_id) / "mcp_grants.json").get("servers", {})
        definitions = _read_json(Path(__file__).with_name("mcp_servers.json"))
    except OSError:
        return {}
    if not isinstance(grants, dict):
        return {}
    servers = {}
    for name, grant in grants.items():
        if (not isinstance(name, str) or not SERVER_RE.fullmatch(name)
                or name in reserved or not isinstance(grant, dict) or grant.get("direct") is not True):
            continue
        server = direct_definition(definitions.get(name))
        if server is None:
            continue
        if "url" in server:
            reachable, reason = _reachable(server["url"])
            if not reachable:
                with _lock:
                    now = time.monotonic()
                    if _logged.get(name, 0) <= now:
                        print(f"MCP server {name} unreachable, skipped for this start: {reason}",
                              file=sys.stderr, flush=True)
                        _logged[name] = now + PROBE_TTL
                continue
        servers[name] = server
    return servers
