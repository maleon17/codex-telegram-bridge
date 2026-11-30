"""Direct administrator MCP grants without root or network access."""

import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import isolation
import tenant_direct_mcp as direct


class DirectMCPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = self.root / "control" / "2"
        self.control.mkdir(parents=True)
        self.definitions = self.root / "definitions.json"
        self.grants = self.control / "mcp_grants.json"
        self.env = patch.dict(os.environ, {
            "BRIDGE_TENANT_CONTROL_DIR": str(self.root / "control"),
            "BRIDGE_ISOLATED_MCP_DIR": str(self.root / "missing-mcp"),
            "OWNER_ID": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        direct._cache.clear()
        direct._logged.clear()
        self.reader = direct._read_json
        def read(path):
            return self.reader(self.definitions if Path(path).name == "mcp_servers.json" else path)
        self.read_patch = patch.object(direct, "_read_json", side_effect=read)
        self.read_patch.start()
        self.addCleanup(self.read_patch.stop)

    def _save(self, definitions, grants):
        for path, content in ((self.definitions, definitions), (self.grants, {"servers": grants})):
            path.write_text(json.dumps(content), encoding="utf-8")
            path.chmod(0o600)

    def test_admin_stdio_and_invalid_definition(self):
        self._save({"good": {"type": "stdio", "command": "/bin/true", "args": ["x"], "env": {"A": "B"}},
                    "bad": {"type": "stdio", "command": "relative", "args": [], "env": {}}},
                   {"good": {"direct": True}, "bad": {"direct": True}})
        with patch.object(isolation, "ensure_tenant", return_value={"role": "admin", "exchange": str(self.root)}):
            servers = isolation.isolated_mcp_servers("2")
            self.assertEqual(set(servers), {"good"})
            overrides = isolation.isolated_mcp_overrides("2")
            self.assertIn('mcp_servers.good.command="/bin/true"', overrides)
        with patch.object(isolation, "ensure_tenant", return_value={"role": "member", "exchange": str(self.root)}):
            self.assertEqual(isolation.isolated_mcp_servers("2"), {})

    def test_unreachable_http_is_skipped_without_endpoint_log(self):
        url = "https://example.invalid/mcp?secret=hidden"
        self._save({"remote": {"type": "http", "url": url, "headers": {"Authorization": "secret"}}},
                   {"remote": {"direct": True}})
        output = io.StringIO()
        with patch.object(isolation, "ensure_tenant", return_value={"role": "admin", "exchange": str(self.root)}), \
                patch.object(direct.socket, "create_connection", side_effect=ConnectionRefusedError) as connect, \
                contextlib.redirect_stderr(output):
            self.assertEqual(isolation.isolated_mcp_servers("2"), {})
            self.assertEqual(isolation.isolated_mcp_servers("2"), {})
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(output.getvalue().count("remote unreachable"), 1)
        self.assertNotIn(url, output.getvalue())
        self.assertNotIn("secret", output.getvalue())

    def test_reachable_http_override_and_preflight(self):
        url = "https://example.invalid/mcp"
        self._save({"remote": {"type": "http", "url": url, "headers": {"Authorization": "fixture"}}},
                   {"remote": {"direct": True}})
        def list_result(argv, **kwargs):
            configured = any("mcp_servers.remote.url" in str(item) for item in argv)
            entries = ([{"name": "remote", "enabled": True, "transport": {
                "type": "streamable_http", "url": url, "http_headers": {"Authorization": "fixture"}}}]
                if configured else [])
            return SimpleNamespace(returncode=0, stdout=json.dumps(entries), stderr="")
        with patch.object(isolation, "ensure_tenant", return_value={"role": "admin", "exchange": str(self.root)}), \
                patch.object(direct.socket, "create_connection") as connect, \
                patch.object(isolation, "tenant_run_argv", side_effect=lambda *a, **kw: ["codex", *kw["args"]]), \
                patch.object(isolation.subprocess, "run", side_effect=list_result):
            connect.return_value.__enter__.return_value = None
            overrides = isolation.isolated_mcp_overrides("2")
            self.assertIn('mcp_servers.remote.url="https://example.invalid/mcp"', overrides)
            self.assertIn('mcp_servers.remote.http_headers={"Authorization" = "fixture"}', overrides)
            isolation.assert_empty_mcp("2", "main")

    def test_non_admin_extra_mcp_preflight_fails(self):
        self._save({"good": {"type": "stdio", "command": "/bin/true"}},
                   {"good": {"direct": True}})
        with patch.object(isolation, "ensure_tenant", return_value={"role": "member", "exchange": str(self.root)}), \
                patch.object(isolation, "tenant_run_argv", return_value=["codex"]), \
                patch.object(isolation.subprocess, "run", return_value=SimpleNamespace(
                    returncode=0, stdout='[{"name":"extra"}]', stderr="")):
            with self.assertRaises(isolation.TenantUnavailable):
                isolation.assert_empty_mcp("2", "main")


if __name__ == "__main__":
    unittest.main()
