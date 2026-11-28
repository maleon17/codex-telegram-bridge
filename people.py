"""Read-only access to the shared Telegram people registry."""

import json
import os
import re
import subprocess
import sys
import time


PEOPLE_FILE = "/var/lib/telegram-people/people.json"
ROLE_HELPER = "/usr/local/sbin/tenant-role"
_cache_key = None
_cache_ids = frozenset()
_error_logged = False
_admins_cache = set()
_admins_until = 0.0


def _path():
    return os.environ.get("BRIDGE_PEOPLE_FILE") or PEOPLE_FILE


def _owner():
    return str(os.environ.get("OWNER_ID", ""))


def _valid_id(value):
    return (isinstance(value, (str, int)) and not isinstance(value, bool)
            and bool(re.fullmatch(r"[0-9]{1,15}", str(value))))


def _log_error(exc):
    global _error_logged
    if not _error_logged:
        print(f"Could not read people registry: {exc}", file=sys.stderr, flush=True)
        _error_logged = True


def allowed_ids():
    """Return enabled IDs, or None only when the registry is absent."""
    global _cache_key, _cache_ids, _error_logged
    path = _path()
    try:
        st = os.stat(path)
    except FileNotFoundError:
        _cache_key = None
        _cache_ids = frozenset()
        return None
    except OSError as exc:
        _log_error(exc)
        return set()
    key = (path, st.st_mtime_ns, st.st_size, st.st_ino)
    if key != _cache_key:
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
            if (not isinstance(data, dict) or data.get("version") != 1
                    or not isinstance(data.get("people"), dict)):
                raise ValueError("invalid people.json")
            records = data["people"]
            if any(not isinstance(record, dict) for record in records.values()):
                raise ValueError("invalid people.json record")
            _cache_ids = frozenset(
                value for value, record in records.items()
                if record.get("enabled") is True
            )
            _error_logged = False
        except (OSError, ValueError, TypeError, UnicodeError) as exc:
            _cache_ids = frozenset()
            _log_error(exc)
        _cache_key = key
    return set(_cache_ids)


def is_allowed(value):
    if _owner() and str(value) == _owner():
        return True
    if not _valid_id(value):
        return False
    return str(value) in (allowed_ids() or ())


def admins():
    global _admins_cache, _admins_until
    now = time.monotonic()
    if now < _admins_until:
        return set(_admins_cache)
    try:
        result = subprocess.run(
            ["sudo", "-n", ROLE_HELPER, "list"],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode:
            raise ValueError(result.stderr)
        data = json.loads(result.stdout)
        ids = list(data.get("static", [])) + list(data.get("dynamic", [])) if isinstance(data, dict) else data
        _admins_cache = {str(item) for item in ids if _valid_id(item)}
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        _admins_cache = set()
    _admins_until = now + 15
    return set(_admins_cache)


def role_of(value):
    if _owner() and str(value) == _owner():
        return "owner"
    if not _valid_id(value):
        return "none"
    if str(value) in admins():
        return "admin"
    return "member" if is_allowed(value) else "none"
