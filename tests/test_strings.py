import contextvars
from collections import Counter
import re
from string import Formatter
import unittest

from strings import COMMAND_DESCRIPTIONS, STRINGS, current_language, t


ALLOWED_IDENTICAL = {
    "uk": {
        # These are natural Ukrainian words and abbreviations shared with Russian.
        "account_plan_line", "process_agent_label", "process_plan_label",
        "process_result_label", "process_sleep_seconds", "thinking_placeholder",
        "usage_context_line", "usage_plan_line",
        # Bash and tool names are fixed; this line contains only a supplied summary.
        "process_bash_label", "process_tool_label", "update_summary_line",
    },
    "kk": {
        # Agent and Context are established loanwords in this catalog.
        "process_agent_label", "usage_context_line",
        # Bash and tool names are fixed; this line contains only a supplied summary.
        "process_bash_label", "process_tool_label", "update_summary_line",
    },
    "de": {
        # Agent and Plan are German words too; s is a unit abbreviation.
        "process_agent_label", "process_plan_label", "process_sleep_seconds",
        # Bash and tool names are fixed; this line contains only a supplied summary.
        "process_bash_label", "process_tool_label", "update_summary_line",
    },
}


class StringCatalogTests(unittest.TestCase):
    def test_templates_format_exactly(self):
        self.assertEqual(
            t("attachment_processing_error", lang="ru", error="таймаут"),
            "Не смог обработать вложение: таймаут",
        )
        self.assertEqual(
            t("model_unavailable", lang="ru", model="gpt-test", picker="Список"),
            "Модель «gpt-test» недоступна.\n\nСписок",
        )

    def test_missing_key_raises(self):
        with self.assertRaises(KeyError):
            t("missing_catalog_key")

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual(t("persona_updated", lang="xx"), STRINGS["en"]["persona_updated"])

    def test_context_language_and_explicit_override(self):
        sentinel = "CONTEXT TRANSLATION"
        original = STRINGS["en"]["persona_updated"]
        STRINGS["en"]["persona_updated"] = sentinel
        token = current_language.set("en")
        try:
            self.assertEqual(t("persona_updated"), sentinel)
            self.assertEqual(t("persona_empty"), STRINGS["en"]["persona_empty"])
            self.assertEqual(t("persona_updated", lang="ru"), STRINGS["ru"]["persona_updated"])
        finally:
            current_language.reset(token)
            STRINGS["en"]["persona_updated"] = original

    def test_translations_have_same_keys_and_placeholders(self):
        formatter = Formatter()
        source = STRINGS["ru"]
        for language in ("en", "uk", "kk", "de"):
            translated = STRINGS[language]
            self.assertEqual(set(translated), set(source), language)
            for key, original in source.items():
                with self.subTest(language=language, key=key):
                    source_fields = Counter(name for _, name, _, _ in formatter.parse(original) if name)
                    translated_fields = Counter(name for _, name, _, _ in formatter.parse(translated[key]) if name)
                    self.assertEqual(translated_fields, source_fields)
                    if language in ("en", "de"):
                        self.assertIsNone(re.search(r"[\u0400-\u04ff]", translated[key]))
                    if language in ("uk", "kk") and key not in ALLOWED_IDENTICAL[language]:
                        self.assertNotEqual(translated[key], original)
                    if language == "de" and key not in ALLOWED_IDENTICAL["de"]:
                        self.assertNotEqual(translated[key], STRINGS["en"][key])
        for language, keys in ALLOWED_IDENTICAL.items():
            reference = STRINGS["en"] if language == "de" else source
            for key in keys:
                with self.subTest(language=language, allowed_key=key):
                    self.assertEqual(STRINGS[language][key], reference[key])

    def test_fresh_context_defaults_to_english(self):
        self.assertEqual(
            contextvars.Context().run(t, "persona_updated"),
            STRINGS["en"]["persona_updated"],
        )

    def test_command_descriptions_cover_every_language(self):
        self.assertEqual(set(COMMAND_DESCRIPTIONS), set(STRINGS))
        source = set(COMMAND_DESCRIPTIONS["ru"])
        for language, descriptions in COMMAND_DESCRIPTIONS.items():
            self.assertEqual(set(descriptions), source, language)
            self.assertTrue(all(3 <= len(value) <= 256 for value in descriptions.values()))
            for command, description in descriptions.items():
                with self.subTest(language=language, command=command):
                    if language in ("en", "de"):
                        self.assertIsNone(re.search(r"[\u0400-\u04ff]", description))
                    if language in ("uk", "kk"):
                        self.assertNotEqual(description, COMMAND_DESCRIPTIONS["ru"][command])
                    if language == "de":
                        self.assertNotEqual(description, COMMAND_DESCRIPTIONS["en"][command])


if __name__ == "__main__":
    unittest.main()
