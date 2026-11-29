"""Default language follows the owner until a chat saves its own choice."""

import contextvars
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class DefaultLanguageTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        root = Path(self.scratch.name)
        with patch.dict(os.environ, {
            "HOME": str(root), "OWNER_ID": "1", "TELEGRAM_BOT_TOKEN": "000000:test",
            "CODEX_BOT_STATE_FILE": str(root / "state.json"),
            "CODEX_BOT_ACCOUNTS_DIR": str(root / "accounts"),
            "CODEX_HOME": str(root / "owner-home"), "TELEGRAM_API_URL": "",
        }):
            spec = importlib.util.spec_from_file_location("default_language_test_bot", ROOT / "bot.py")
            self.bot = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.bot)

    def tearDown(self):
        self.scratch.cleanup()

    def test_inheritance_and_explicit_choice(self):
        bot = self.bot
        self.assertEqual(bot.default_language(bot.state_db), "en")
        self.assertEqual(bot.get_language(2), "en")
        bot.chat_state(2)
        self.assertNotIn("language", bot.state_db["chats"]["2"])

        bot.update_state(1, language="uk")
        self.assertEqual(bot.get_language(2), "uk")
        bot._set_chat_language(2)
        self.assertEqual(bot.current_language.get(), "uk")
        with patch.object(bot, "_ensure_tenant_mcp_config"):
            persona = bot.tenant_codex_home(2) / "AGENTS.md"
        self.assertEqual(persona.read_text(encoding="utf-8"),
                         (ROOT / "personality.example.uk.md").read_text(encoding="utf-8"))

        bot.update_state(1, language="de")
        self.assertEqual(bot.get_language(2), "de")
        bot.update_state(2, language="kk")
        self.assertEqual(bot.get_language(2), "kk")
        bot.update_state(1, language="en")
        self.assertEqual(bot.get_language(2), "kk")

        with patch.object(bot, "tg_call", return_value={"ok": True}) as telegram:
            bot.register_commands()
        base = [call.args[1] for call in telegram.call_args_list
                if call.args[0] == "setMyCommands"
                and "language_code" not in call.args[1] and "scope" not in call.args[1]]
        self.assertEqual(base[-1]["commands"][0]["description"],
                         bot.COMMAND_DESCRIPTIONS["en"]["new"])

        with patch.object(bot, "tg_call", return_value={"ok": True}), \
                patch.object(bot, "send_plain", return_value={"ok": True}), \
                patch.object(bot.threading, "Thread"):
            self.assertTrue(bot.handle_command(2, "/language uk"))
        self.assertEqual(bot.state_db["chats"]["2"]["language"], "uk")
        bot.update_state(1, language="de")
        self.assertEqual(bot.get_language(2), "uk")

    def test_missing_or_invalid_owner_language_and_catalog_default(self):
        bot = self.bot
        bot.state_db["chats"] = {}
        self.assertEqual(bot.get_language(2), "en")
        bot.update_state(1, language="xx")
        self.assertEqual(bot.default_language(bot.state_db), "en")
        self.assertEqual(bot.get_language(2), "en")
        self.assertEqual(contextvars.Context().run(bot.current_language.get), "en")
        self.assertEqual(contextvars.Context().run(bot.t, "persona_updated"),
                         bot.t("persona_updated", lang="en"))
        self.assertEqual(bot.t("persona_updated", lang="xx"), bot.t("persona_updated", lang="en"))


if __name__ == "__main__":
    unittest.main()
