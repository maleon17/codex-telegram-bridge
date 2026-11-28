"""Shared registry reads and isolation use only temporary fixtures."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bot
import isolation
import people


OWNER = "123456789"
MEMBER = "234567890"
DISABLED = "345678901"
REJECTED = "456789012"
EXTRA = "567890123"


class PeopleRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "people.json"
        self.whitelist = Path(self.temp.name) / "whitelist.txt"
        self.env = patch.dict(os.environ, {
            "OWNER_ID": OWNER, "BRIDGE_PEOPLE_FILE": str(self.path),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.whitelist_patch = patch.object(bot, "WHITELIST_FILE", self.whitelist)
        self.whitelist_patch.start()
        self.addCleanup(self.whitelist_patch.stop)
        self.owner_patch = patch.object(bot, "OWNER_ID", int(OWNER))
        self.owner_patch.start()
        self.addCleanup(self.owner_patch.stop)
        self.isolation_patch = patch.multiple(
            isolation, BRIDGE_ISOLATION="on", ISOLATED_TENANTS=frozenset(),
            BRIDGE_ISOLATION_EXEMPT=frozenset(),
        )
        self.isolation_patch.start()
        self.addCleanup(self.isolation_patch.stop)
        people._cache_key = None
        people._cache_ids = frozenset()
        people._error_logged = False
        people._admins_until = 0.0

    def write_registry(self):
        self.path.write_text(json.dumps({"version": 1, "people": {
            MEMBER: {"enabled": True, "rejected_until": None},
            DISABLED: {"enabled": False, "rejected_until": None},
            REJECTED: {"enabled": False, "rejected_until": "2099-01-01T00:00:00+00:00"},
        }}), encoding="utf-8")

    def test_registry_replaces_whitelist_and_is_cached_until_changed(self):
        self.whitelist.write_text(EXTRA)
        self.write_registry()
        original = self.path.read_bytes(), self.path.stat().st_mtime_ns
        self.assertEqual(bot.load_whitelist(), {OWNER, MEMBER})
        self.assertTrue(people.is_allowed(OWNER))
        with patch.dict(os.environ, {"OWNER_ID": "1"}):
            self.assertTrue(people.is_allowed(1))
            self.assertEqual(people.role_of(1), "owner")
        self.assertTrue(people.is_allowed(MEMBER))
        self.assertFalse(people.is_allowed(DISABLED))
        self.assertFalse(people.is_allowed(REJECTED))
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), original)
        with patch("people.json.load", side_effect=AssertionError("cache missed")):
            self.assertEqual(bot.load_whitelist(), {OWNER, MEMBER})
        self.path.write_text(json.dumps({"version": 1, "people": {EXTRA: {"enabled": True}}}))
        self.assertEqual(bot.load_whitelist(), {OWNER, EXTRA})

    def test_missing_registry_uses_legacy_whitelist_without_creating_registry(self):
        self.whitelist.write_text(f"{MEMBER}, {EXTRA}\n")
        self.assertEqual(bot.load_whitelist(), {OWNER, MEMBER, EXTRA})
        self.assertTrue(people.is_allowed(OWNER))
        self.assertFalse(people.is_allowed(MEMBER))
        self.assertFalse(self.path.exists())
        self.assertFalse((self.path.parent / "people.json.lock").exists())

    def test_every_enabled_registry_id_is_included(self):
        self.path.write_text(json.dumps({"version": 1, "people": {
            "2": {"enabled": True}, "3": {"enabled": False},
        }}))
        self.assertEqual(bot.load_whitelist(), {OWNER, "2"})
        self.assertTrue(people.is_allowed("2"))
        self.assertTrue(isolation.tenant_isolated("2"))

    def test_corrupt_registry_fails_closed_and_logs_once(self):
        self.whitelist.write_text(EXTRA)
        self.path.write_text("{broken")
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(bot.load_whitelist(), {OWNER})
            self.assertEqual(bot.load_whitelist(), {OWNER})
            self.assertFalse(people.is_allowed(EXTRA))
        self.assertEqual(errors.getvalue().count("Could not read people registry"), 1)
        self.assertEqual(self.path.read_text(), "{broken")

    def test_unreadable_registry_fails_closed(self):
        self.write_registry()
        with patch("builtins.open", side_effect=PermissionError("denied")):
            with redirect_stderr(io.StringIO()):
                self.assertEqual(bot.load_whitelist(), {OWNER})
                self.assertFalse(people.is_allowed(MEMBER))
        self.assertTrue(self.path.exists())

    def test_roles_and_admin_cache(self):
        self.write_registry()
        response = SimpleNamespace(returncode=0, stdout=json.dumps({
            "static": [DISABLED], "dynamic": [EXTRA],
        }), stderr="")
        with patch("people.subprocess.run", return_value=response) as run:
            self.assertEqual(people.role_of(OWNER), "owner")
            self.assertEqual(people.role_of(MEMBER), "member")
            self.assertEqual(people.role_of(DISABLED), "admin")
            self.assertEqual(people.role_of(EXTRA), "admin")
            self.assertEqual(people.role_of(REJECTED), "none")
            self.assertEqual(people.role_of("bad"), "none")
            self.assertEqual(run.call_count, 1)

    def test_isolation_registry_exempt_legacy_and_delegate_slots(self):
        self.write_registry()
        self.assertFalse(isolation.tenant_isolated(OWNER))
        self.assertFalse(isolation.tenant_isolated("delegate:" + OWNER))
        self.assertTrue(isolation.tenant_isolated(MEMBER))
        self.assertTrue(isolation.tenant_isolated("delegate:" + MEMBER))
        self.assertFalse(isolation.tenant_isolated(DISABLED))
        with patch.object(isolation, "BRIDGE_ISOLATION_EXEMPT", frozenset({MEMBER, EXTRA})):
            self.assertFalse(isolation.tenant_isolated(MEMBER))
            with patch.object(isolation, "ISOLATED_TENANTS", frozenset({EXTRA, OWNER})):
                self.assertFalse(isolation.tenant_isolated(EXTRA))
                self.assertFalse(isolation.tenant_isolated(OWNER))
        with patch.object(isolation, "ISOLATED_TENANTS", frozenset({EXTRA})):
            self.assertTrue(isolation.tenant_isolated(EXTRA))
        self.path.unlink()
        self.assertFalse(isolation.tenant_isolated(MEMBER))
        with patch.object(isolation, "ISOLATED_TENANTS", frozenset({EXTRA})):
            self.assertTrue(isolation.tenant_isolated(EXTRA))
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
