"""Owner migration uses only temporary Codex homes and mocked ownership."""

import argparse
import importlib.util
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "migrate_owner_codex.py"
spec = importlib.util.spec_from_file_location("migrate_owner_codex", SCRIPT)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class OwnerMigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "old" / ".codex"
        self.source.mkdir(parents=True)
        self.tenant = self.root / "tenant"
        self.tenant.mkdir()
        self.project = self.root / "old" / "project"
        self.new_project = self.tenant / "workspace" / "project"
        rollout = self.source / "sessions" / "day" / "rollout.jsonl"
        rollout.parent.mkdir(parents=True)
        rollout.write_text('{"cwd":"' + str(self.project) + '"}\n', encoding="utf-8")
        (self.source / "auth.json").write_text('{"fixture":"auth"}', encoding="utf-8")
        (self.source / "config.toml").write_text(
            f'[projects."{self.project}"]\ntrust_level = "trusted"\n'
            '[mcp_servers.legacy]\ncommand = "/bin/true"\n', encoding="utf-8")
        with sqlite3.connect(self.source / "state_5.sqlite") as db:
            db.execute("CREATE TABLE threads (id TEXT, cwd TEXT, rollout_path TEXT)")
            db.execute("INSERT INTO threads VALUES (?, ?, ?)",
                       ("thread-1", str(self.project), str(rollout)))
        self.args = argparse.Namespace(tenant_id="123", tenant_home=str(self.tenant),
            source=str(self.source), map_path=[f"{self.project}={self.new_project}"],
            execute=False, force=False)
        self.owner = patch.object(migration.pwd, "getpwnam", return_value=SimpleNamespace(
            pw_dir=str(self.tenant), pw_uid=1234, pw_gid=1234))
        self.owner.start()
        self.addCleanup(self.owner.stop)

    def test_dry_run_does_not_write(self):
        migration.run(self.args)
        self.assertFalse((self.tenant / ".codex-bridge").exists())

    def test_config_with_paths_mapped_onto_one_project_has_no_duplicate_tables(self):
        other = self.root / "old" / "project-link"
        (self.source / "config.toml").write_text(
            f'[projects."{self.project}"]\ntrust_level = "trusted"\n'
            f'[projects."{other}"]\ntrust_level = "trusted"\n', encoding="utf-8")
        self.args.map_path = [f"{self.project}={self.new_project}", f"{other}={self.new_project}"]
        self.args.execute = True
        with patch.object(migration.os, "geteuid", return_value=0), patch.object(migration.os, "chown"):
            migration.run(self.args)
        text = (self.tenant / ".codex-bridge" / "config.toml").read_text()
        self.assertEqual(text.count(f'[projects."{self.new_project}"]'), 1)

    def test_linked_auth_json_is_copied_as_a_regular_file(self):
        shared = self.root / "old" / "shared-auth.json"
        shared.write_text('{"fixture":"shared"}', encoding="utf-8")
        (self.source / "auth.json").unlink()
        (self.source / "auth.json").symlink_to(shared)
        self.args.execute = True
        with patch.object(migration.os, "geteuid", return_value=0), patch.object(migration.os, "chown"):
            migration.run(self.args)
        copied = self.tenant / ".codex-bridge" / "auth.json"
        self.assertFalse(copied.is_symlink())
        self.assertEqual(copied.read_bytes(), shared.read_bytes())

    def test_execute_rewrites_verifies_and_refuses_overwrite(self):
        self.args.execute = True
        with patch.object(migration.os, "geteuid", return_value=0), \
                patch.object(migration.os, "chown"):
            migration.run(self.args)
            target = self.tenant / ".codex-bridge"
            rollout = target / "sessions" / "day" / "rollout.jsonl"
            self.assertIn(str(self.new_project), rollout.read_text())
            self.assertEqual((target / "auth.json").read_bytes(), (self.source / "auth.json").read_bytes())
            config = (target / "config.toml").read_text()
            self.assertIn(str(self.new_project), config)
            self.assertNotIn("mcp_servers", config)
            self.assertEqual(stat.S_IMODE((target / "auth.json").stat().st_mode), 0o600)
            with sqlite3.connect(target / "state_5.sqlite") as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.execute("SELECT cwd FROM threads").fetchone()[0], str(self.new_project))
            with self.assertRaises(FileExistsError):
                migration.run(self.args)


if __name__ == "__main__":
    unittest.main()
