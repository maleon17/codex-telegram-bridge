"""Hermetic speech, video ingestion, and inbox retention tests."""

import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

with tempfile.TemporaryDirectory() as test_state, \
        patch.dict(os.environ, {
            "CODEX_BOT_STATE_FILE": str(Path(test_state) / "state.json"),
            "CODEX_BOT_ACCOUNTS_DIR": str(Path(test_state) / "accounts"),
        }):
    import bot
import speech
import tenant_exchange
from strings import t


class Response:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.value).encode()


class SpeechVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.audio = self.root / "sample.ogg"
        self.audio.write_bytes(b"audio")

    def test_gemini_request_and_local_fallback(self):
        seen = []

        def urlopen(request, timeout):
            seen.append((request, timeout))
            return Response({"candidates": [{"content": {"parts": [{"text": "spoken words"}]}}]})

        with patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET-MARKER", "GEMINI_MODEL": "test-model"}), \
                patch.object(speech.urllib.request, "urlopen", side_effect=urlopen), \
                patch.object(speech, "local_voice_transcription_available", return_value=False):
            self.assertEqual(speech.transcribe_audio(str(self.audio)), "spoken words")
            self.assertTrue(speech.voice_transcription_available())
        request, timeout = seen[0]
        body = json.loads(request.data)
        self.assertEqual(request.get_header("X-goog-api-key"), "SECRET-MARKER")
        self.assertTrue(request.full_url.endswith("/test-model:generateContent"))
        self.assertEqual(timeout, 60)
        self.assertEqual(body["generationConfig"]["temperature"], 0)
        self.assertEqual(base64.b64decode(body["contents"][0]["parts"][0]["inline_data"]["data"]), b"audio")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET-MARKER"}), \
                patch.object(speech.urllib.request, "urlopen", return_value=Response({"candidates": []})), \
                patch.object(speech, "local_voice_transcription_available", return_value=True), \
                patch.object(speech, "_local_transcriber", return_value="local") as local:
            self.assertEqual(speech.transcribe_audio(str(self.audio)), "local")
        local.assert_called_once_with(str(self.audio))

        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), \
                patch.object(speech.urllib.request, "urlopen", side_effect=AssertionError("network")), \
                patch.object(speech, "local_voice_transcription_available", return_value=True), \
                patch.object(speech, "_local_transcriber", return_value="offline"):
            self.assertEqual(speech.transcribe_audio(str(self.audio)), "offline")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "SECRET-MARKER"}), \
                patch.object(speech.urllib.request, "urlopen", side_effect=RuntimeError("SECRET-MARKER")), \
                patch.object(speech, "local_voice_transcription_available", return_value=False):
            result = speech.transcribe_audio(str(self.audio))
        self.assertEqual(result, "")
        self.assertNotIn("SECRET-MARKER", result)

    def test_video_chunks_limits_and_cleanup(self):
        video = self.root / "video.mp4"
        video.write_bytes(b"video")
        commands = []
        workdirs = []

        def ffmpeg(*args):
            commands.append(args)
            output = Path(args[-1])
            workdirs.append(output.parent)
            if "segment" in args:
                for number in range(3):
                    Path(str(output).replace("%03d", f"{number:03d}")).write_bytes(b"chunk")
            else:
                output.write_bytes(b"audio")
            return subprocess.CompletedProcess(args, 0, stderr=b"")

        pieces = iter(["first", RuntimeError("failed"), "third"])

        def transcribe(*_args, **_kwargs):
            value = next(pieces)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.dict(os.environ, {"GEMINI_API_KEY": "key"}), \
                patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(speech, "_ffmpeg", side_effect=ffmpeg), \
                patch.object(speech, "transcribe_audio", side_effect=transcribe):
            result = speech.transcribe_video_audio(str(video), duration=7300)
        self.assertIn("first", result)
        self.assertIn("third", result)
        self.assertIn(t("video_chunk_failed", number=2), result)
        self.assertIn(t("video_duration_limit"), result)
        self.assertTrue(any("7200" in args and "0:a:0" in args for args in commands))
        self.assertTrue(any("600" in args and "segment" in args for args in commands))
        self.assertTrue(all(not path.exists() for path in workdirs))

        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}), \
                patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(speech, "_ffmpeg", side_effect=ffmpeg), \
                patch.object(speech, "transcribe_audio", return_value="x" * 7000):
            result = speech.transcribe_video_audio(str(video), duration=3600)
        self.assertEqual(len(result), 6000)
        self.assertIn(t("video_text_truncated"), result)
        self.assertTrue(result.endswith(t("video_whisper_limit")))
        self.assertIn("1200", commands[-2])
        self.assertTrue(all(not path.exists() for path in workdirs))

    def test_video_extract_failures(self):
        with patch.object(speech, "voice_transcription_available", return_value=False):
            self.assertEqual(speech.transcribe_video_audio("unused"), t("video_transcription_unavailable"))
        with patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(speech, "_ffmpeg", return_value=subprocess.CompletedProcess([], 1, stderr=b"Stream map '0:a:0' matches no streams")):
            self.assertEqual(speech.transcribe_video_audio("unused"), t("video_no_audio"))
        with patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(speech, "_ffmpeg", side_effect=FileNotFoundError):
            self.assertEqual(speech.transcribe_video_audio("unused"), t("video_no_ffmpeg"))

    def test_video_mp3_fallback_and_localized_notes(self):
        commands = []

        def ffmpeg(*args):
            commands.append(args)
            if "libopus" in args:
                return subprocess.CompletedProcess(args, 1, stderr=b"Unknown encoder")
            output = Path(args[-1])
            if "segment" in args:
                Path(str(output).replace("%03d", "000")).write_bytes(b"chunk")
            else:
                output.write_bytes(b"audio")
            return subprocess.CompletedProcess(args, 0, stderr=b"")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "key"}), \
                patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(speech, "_ffmpeg", side_effect=ffmpeg), \
                patch.object(speech, "transcribe_audio", return_value="spoken"):
            self.assertIn("spoken", speech.transcribe_video_audio("video.mp4"))
        self.assertTrue(any("libmp3lame" in command for command in commands))
        for language in ("ru", "en", "uk", "kk", "de"):
            self.assertIn("/tmp/video.mp4", t("video_attached", lang=language, path="/tmp/video.mp4"))
            self.assertIn("ffmpeg -i /tmp/video.mp4 -vf fps=1/5",
                          t("video_frames_hint", lang=language, path="/tmp/video.mp4"))

    def test_video_ingestion_in_both_modes_and_download_failure(self):
        video = self.root / "video.mp4"
        video.write_bytes(b"video")
        message = {"chat": {"id": 1}, "video": {"file_id": "file", "file_name": "video.mp4", "file_size": 123, "duration": 45}}
        self.assertTrue(bot._has_downloadable_media(message))
        for isolated in (False, True):
            with self.subTest(isolated=isolated), \
                    patch.object(bot, "tenant_isolated", return_value=isolated), \
                    patch.object(bot, "download_telegram_file", return_value=str(video)) as download, \
                    patch.object(speech, "transcribe_video_audio", return_value="spoken") as transcribe:
                inputs, paths, failures = bot.message_inputs(message)
            download.assert_called_once_with("file", "video.mp4", chat_id=1, file_size=123)
            transcribe.assert_called_once_with(str(video), duration=45)
            self.assertEqual(paths, [str(video)])
            self.assertEqual(failures, [])
            prompt = "\n".join(item.get("text", "") for item in inputs)
            self.assertIn(str(video), prompt)
            self.assertIn("spoken", prompt)
            self.assertIn(f"ffmpeg -i {video} -vf fps=1/5", prompt)

        error = bot.AttachmentDownloadError("network", "download failed")
        with patch.object(bot, "download_telegram_file", side_effect=error), \
                patch.object(speech, "transcribe_video_audio") as transcribe:
            inputs, paths, failures = bot.message_inputs(message)
        self.assertEqual(paths, [])
        self.assertEqual(failures, [error])
        self.assertIn("Файл не скачан", "\n".join(item.get("text", "") for item in inputs))
        transcribe.assert_not_called()

    def test_voice_uses_speech_transcription(self):
        message = {"chat": {"id": 1}, "voice": {"file_id": "voice"}}
        with patch.object(speech, "voice_transcription_available", return_value=True), \
                patch.object(bot, "download_telegram_file", return_value=str(self.audio)), \
                patch.object(speech, "transcribe_audio", return_value="spoken") as transcribe:
            inputs, paths, failures = bot.message_inputs(message)
        self.assertEqual(paths, [str(self.audio)])
        self.assertEqual(failures, [])
        self.assertIn("spoken", "\n".join(item.get("text", "") for item in inputs))
        transcribe.assert_called_once_with(str(self.audio))

    def test_inbox_retention_24_hours(self):
        self.assertEqual(tenant_exchange.INBOX_MAX_AGE_S, 86400)
        self.assertEqual(tenant_exchange.INBOX_MAX_BYTES, 500 * 1024 * 1024)
        inbox = self.root / "inbox"
        inbox.mkdir()
        stale = inbox / "stale"
        fresh = inbox / "fresh"
        stale.write_bytes(b"old")
        fresh.write_bytes(b"new")
        now = time.time()
        os.utime(stale, (now - 86401, now - 86401))
        os.utime(fresh, (now - 86399, now - 86399))
        fd = os.open(inbox, os.O_RDONLY)
        try:
            tenant_exchange.prune_inbox(fd, now=now)
        finally:
            os.close(fd)
        self.assertFalse(stale.exists())
        self.assertTrue(fresh.exists())


if __name__ == "__main__":
    unittest.main()
