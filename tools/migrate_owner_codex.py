#!/usr/bin/env python3
"""Copy an owner's Codex data into an isolated tenant home (dry run by default)."""

import argparse
import hashlib
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import stat
import tempfile


def _hash(data):
    return hashlib.sha256(data).digest()


def _maps(values, old_home, new_home):
    if not values:
        raise ValueError("at least one explicit --map-path OLD=NEW is required")
    pairs = []
    for value in values:
        old, separator, new = value.partition("=")
        if not separator or not Path(old).is_absolute() or not Path(new).is_absolute() or old == new:
            raise ValueError("--map-path requires distinct absolute OLD=NEW paths")
        pairs.append((old.rstrip("/"), new.rstrip("/")))
    pairs.append((str(old_home), str(new_home)))
    return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)


def _rewrite(text, pairs):
    for before, after in pairs:
        text = re.sub(r"(?<![A-Za-z0-9_./-])" + re.escape(before) + r"(?=/|[\"\s,}]|$)",
                      lambda match: after, text)
    return text


def _config_without_mcp(text):
    """The isolated runtime gets MCPs only from bridge-owned grants.

    Rewriting several old project paths onto one new path can repeat a table header, which TOML
    rejects: keep the first table of each name.
    """
    kept = []
    in_mcp = False
    seen = set()
    skip = False
    for line in text.splitlines(keepends=True):
        section = re.match(r"^\s*\[([^]]+)\]", line)
        if section:
            name = section.group(1).strip()
            in_mcp = name == "mcp_servers" or name.startswith("mcp_servers.")
            skip = name in seen
            seen.add(name)
        if not in_mcp and not skip:
            kept.append(line)
    return "".join(kept)


def _regular(path):
    mode = path.lstat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError("source contains a non-regular file")


def _files(source, target):
    pairs = []
    sessions = source / "sessions"
    if sessions.is_dir():
        for path in sorted(sessions.rglob("*")):
            if path.is_symlink():
                raise ValueError("source sessions contain a link")
            if path.is_file():
                _regular(path)
                pairs.append((path, target / "sessions" / path.relative_to(sessions)))
    for name in ("auth.json", "config.toml"):
        path = source / name
        if name == "auth.json" and path.is_symlink():
            # an account's login is usually a link to the shared login: copy the file it points to
            resolved = Path(os.path.realpath(path))
            _regular(resolved)
            pairs.append((resolved, target / name))
        elif path.exists() or path.is_symlink():
            _regular(path)
            pairs.append((path, target / name))
    databases = []
    for path in sorted(source.iterdir()):
        if path.suffix in (".sqlite", ".db"):
            _regular(path)
            databases.append((path, target / path.name))
    if not databases:
        raise FileNotFoundError("no SQLite state databases found")
    return pairs, databases


def _thread_ids(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "threads" not in tables:
        return set()
    return {str(row[0]) for row in db.execute('SELECT id FROM "threads"')}


def _rewrite_db(db, pairs):
    tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for table in tables:
        if table.startswith("sqlite_"):
            continue
        quoted = '"' + table.replace('"', '""') + '"'
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({quoted})")}
        for column in ("cwd", "rollout_path"):
            if column not in columns:
                continue
            if column == "cwd":
                for (value,) in db.execute(f'SELECT "cwd" FROM {quoted} WHERE "cwd" IS NOT NULL'):
                    if (isinstance(value, str) and value.startswith("/")
                            and not any(value == old or value.startswith(old + "/") for old, _ in pairs)):
                        raise ValueError("a thread cwd has no explicit path mapping")
            for old, new in pairs:
                db.execute(f'UPDATE {quoted} SET "{column}"=? || substr("{column}", length(?) + 1) '
                           f'WHERE "{column}"=? OR substr("{column}", 1, length(?) + 1)=? || "/"',
                           (new, old, old, old, old))


def _check_db(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("SQLite integrity check failed")


def _owned_directory(path, uid, gid):
    if path.is_symlink():
        raise ValueError("destination directory is a link")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(path, uid, gid)
    path.chmod(0o700)


def _write(target, data, uid, gid):
    if target.is_symlink():
        raise ValueError("destination file is a link")
    _owned_directory(target.parent, uid, gid)
    with target.open("wb") as handle:
        handle.write(data)
    if _hash(target.read_bytes()) != _hash(data):
        raise IOError("file hash mismatch")
    os.chown(target, uid, gid)
    target.chmod(0o600)


def run(args):
    if not str(args.tenant_id).isdecimal():
        raise ValueError("invalid tenant ID")
    if args.execute and os.geteuid() != 0:
        raise PermissionError("--execute requires root")
    account = pwd.getpwnam("t" + str(args.tenant_id))
    tenant_home = Path(args.tenant_home or account.pw_dir)
    if not tenant_home.is_absolute() or not tenant_home.is_dir() or tenant_home.is_symlink():
        raise ValueError("tenant home must be an existing absolute directory")
    source = Path(args.source).expanduser()
    if not source.is_absolute() or not source.is_dir() or source.is_symlink():
        raise ValueError("source Codex home must be an absolute regular directory")
    target = tenant_home / ".codex-bridge"
    maps = _maps(args.map_path, source, target)
    files, databases = _files(source, target)
    collisions = [dst for _, dst in files + databases if dst.exists() or dst.is_symlink()]
    if collisions and not args.force:
        raise FileExistsError(f"{len(collisions)} destination files exist; use --force")
    print(f"{'EXECUTE' if args.execute else 'DRY RUN'}: {len(files)} regular files, "
          f"{len(databases)} SQLite databases, {len(collisions)} existing destinations")
    if not args.execute:
        return
    _owned_directory(target, account.pw_uid, account.pw_gid)
    source_threads = set()
    target_threads = set()
    for original, destination in files:
        data = original.read_bytes()
        if original.name == "auth.json":
            written = data
        elif original.name == "config.toml":
            written = _config_without_mcp(_rewrite(data.decode("utf-8"), maps)).encode("utf-8")
        elif original.suffix == ".jsonl":
            written = _rewrite(data.decode("utf-8"), maps).encode("utf-8")
        else:
            written = data
        _write(destination, written, account.pw_uid, account.pw_gid)
    for original, destination in databases:
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = Path(temporary) / original.name
            with sqlite3.connect(f"file:{original}?mode=ro", uri=True) as old_db, sqlite3.connect(snapshot) as new_db:
                _check_db(old_db)
                source_threads.update(_thread_ids(old_db))
                old_db.backup(new_db)
            with sqlite3.connect(snapshot) as new_db:
                _rewrite_db(new_db, maps)
                new_db.commit()
                new_db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                _check_db(new_db)
                target_threads.update(_thread_ids(new_db))
            _write(destination, snapshot.read_bytes(), account.pw_uid, account.pw_gid)
    if source_threads != target_threads:
        raise ValueError("thread IDs differ after migration")
    print(f"Verified {len(target_threads)} threads, file hashes and SQLite integrity")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--tenant-home", help="override the provisioned tenant home")
    parser.add_argument("--source", required=True, help="source Codex home")
    parser.add_argument("--map-path", action="append", default=[], metavar="OLD=NEW", help="explicit project path mapping; repeatable")
    parser.add_argument("--execute", action="store_true", help="copy data; requires root")
    parser.add_argument("--force", action="store_true", help="overwrite existing destination files")
    run(parser.parse_args(argv))


if __name__ == "__main__":
    main()
