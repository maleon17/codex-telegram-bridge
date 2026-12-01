"""Exercise optional setup wiring in a temporary checkout without network or root."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def write_executable(path, body):
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)


class SetupIsolationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="codex_setup_isolation_")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        self.checkout = self.home / "checkout"
        self.checkout.mkdir(mode=0o700)
        self.checkout.chmod(0o700)
        for name in ("setup.sh", "codex-telegram-bot.service.example"):
            shutil.copyfile(ROOT / name, self.checkout / name)
        self.shims = self.home / "shims"
        self.shims.mkdir(mode=0o700)
        self.shims.chmod(0o700)
        write_executable(self.shims / "codex", 'if [ "$1" = "--version" ]; then echo "codex test"; fi\nexit 0\n')
        write_executable(self.shims / "systemctl", "exit 0\n")
        write_executable(self.shims / "install", "exit 0\n")
        write_executable(self.shims / "sudo", 'if [ "$1" = "-n" ]; then shift; fi\nexec "$@"\n')
        write_executable(self.shims / "id", 'if [ "$1" = "-un" ]; then echo testbridge; else echo "$TEST_GROUPS"; fi\n')
        write_executable(
            self.shims / "python3",
            'if [ -n "${TELEGRAM_TOKEN_TO_CHECK:-}" ]; then echo "Telegram bot token: valid (@test)"; exit 0; fi\n'
            'if [ "$1" = "-m" ] && [ "$2" = "py_compile" ]; then exit 0; fi\n'
            'exec "' + sys.executable + '" "$@"\n',
        )
        self.helpers = self.home / "helpers"
        self.helpers.mkdir(mode=0o700)
        self.helpers.chmod(0o700)
        self.delegate_dir = self.home / "relay" / "_bridge" / "codex"

    def run_setup(self, *, helpers=False, isolation="n", delegate=False,
                  group=False, admin=True, reinstall=False):
        if helpers:
            write_executable(self.helpers / "tenant-provision", "exit 0\n")
            write_executable(self.helpers / "tenant-run", "exit 0\n")
            roles = '["123456789"]' if admin else "[]"
            write_executable(self.helpers / "tenant-role",
                             f"echo '{{\"static\":{roles},\"dynamic\":[]}}'\n")
        if delegate:
            self.delegate_dir.mkdir(parents=True, exist_ok=True)
            self.delegate_dir.parent.parent.chmod(0o700)
            self.delegate_dir.parent.chmod(0o700)
            self.delegate_dir.chmod(0o700)
        env = {
            "PATH": f"{self.shims}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "BOT_TOKEN": "123:fake-token",
            "OWNER_ID": "123456789",
            "SERVICE_NAME": "test-bridge",
            "LOCAL_BOT_API_SETUP": "n",
            "TENANT_HELPER_DIR": str(self.helpers),
            "RELAY_BRIDGE_DIR": str(self.delegate_dir),
            "BRIDGE_PEOPLE_FILE": str(self.home / "people" / "people.json"),
            "TEST_GROUPS": "testbridge telegram-relay" if group else "testbridge",
        }
        if isolation is not None:
            env["ENABLE_ISOLATION"] = isolation
        command = ["bash", str(self.checkout / "setup.sh")]
        if reinstall:
            command.append("--reinstall")
        result = subprocess.run(command, cwd=self.checkout, env=env, text=True,
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return (self.checkout / ".env").read_text(encoding="utf-8"), result.stdout + result.stderr

    def test_no_helpers_does_not_enable_isolation(self):
        environment, output = self.run_setup(isolation="y")
        self.assertNotIn("BRIDGE_ISOLATION=", environment)
        self.assertNotIn("BRIDGE_ISOLATE_OWNER=", environment)
        self.assertNotIn("BRIDGE_DELEGATE_DIR=", environment)
        self.assertNotIn("Enable tenant isolation", output)

    def test_helpers_enable_isolation_and_owner(self):
        environment, output = self.run_setup(helpers=True, isolation="y", admin=False)
        self.assertIn("BRIDGE_ISOLATION=on\n", environment)
        self.assertIn("BRIDGE_ISOLATE_OWNER=on\n", environment)
        self.assertIn("tenant-role grant 123456789", output)

    def test_decline_and_unattended_default_leave_keys_absent(self):
        for answer in ("n", None):
            with self.subTest(answer=answer):
                environment, _ = self.run_setup(helpers=True, isolation=answer,
                                                reinstall=(answer is None))
                self.assertNotIn("BRIDGE_ISOLATION=", environment)
                self.assertNotIn("BRIDGE_ISOLATE_OWNER=", environment)

    def test_delegate_directory_with_group_is_configured_once(self):
        environment, _ = self.run_setup(delegate=True, group=True)
        self.assertIn(f"BRIDGE_DELEGATE_DIR={self.delegate_dir}\n", environment)
        environment, _ = self.run_setup(delegate=True, group=True, reinstall=True)
        self.assertEqual(environment.count("BRIDGE_DELEGATE_DIR="), 1)

    def test_delegate_directory_without_group_warns(self):
        environment, output = self.run_setup(delegate=True)
        self.assertNotIn("BRIDGE_DELEGATE_DIR=", environment)
        self.assertIn("usermod -aG telegram-relay testbridge", output)

    def test_reinstall_preserves_unrelated_and_unselected_keys(self):
        environment, _ = self.run_setup(helpers=True, isolation="y")
        self.assertIn("BRIDGE_ISOLATE_OWNER=on\n", environment)
        with (self.checkout / ".env").open("a", encoding="utf-8") as handle:
            handle.write("UNRELATED_KEY=keep-me\n")
        environment, _ = self.run_setup(helpers=True, isolation="n", reinstall=True)
        self.assertIn("UNRELATED_KEY=keep-me\n", environment)
        self.assertIn("BRIDGE_ISOLATION=on\n", environment)
        self.assertIn("BRIDGE_ISOLATE_OWNER=on\n", environment)
        self.assertEqual(environment.count("BRIDGE_ISOLATION="), 1)


if __name__ == "__main__":
    unittest.main()
