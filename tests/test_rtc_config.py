import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.config import cfg
from app.http import rtc_config


class RtcConfigTest(unittest.TestCase):
    def test_validate_normalizes_uri_and_uses_embedded_token(self):
        uri, token = rtc_config._validate(
            "wss://example.test/v1/tools/rtc?features=assist&token=secret", "")
        self.assertEqual(uri, "wss://example.test/v1/tools/rtc?features=assist")
        self.assertEqual(token, "secret")

    def test_validate_rejects_wrong_scheme_or_missing_path(self):
        uris = (
            "http://127.0.0.1:1/v1/tools/rtc",
            "https://example.test/v1/tools/rtc",
            "wss://example.test",
        )
        with patch.object(cfg, "token_or", lambda: "configured"):
            for uri in uris:
                with self.subTest(uri=uri), self.assertRaises(ValueError):
                    rtc_config._validate(uri, "")

    def test_validate_requires_token(self):
        with patch.object(cfg, "token_or", lambda: ""):
            with self.assertRaisesRegex(ValueError, "Token"):
                rtc_config._validate("wss://example.test/v1/tools/rtc", "")

    def test_write_env_replaces_only_rtc_keys(self):
        with tempfile.TemporaryDirectory() as sandbox:
            env_file = Path(sandbox) / ".env"
            env_file.write_text(
                "# keep\nVOICE_URI=ws://old.invalid/rtc\nLIVE_STAGE_PORT=9000\n"
                "VOICE_TOKEN=old\nVOICE_TOKEN=duplicate\n", encoding="utf-8")
            with patch.object(rtc_config, "ENV_FILE", env_file):
                rtc_config._write_env("wss://example.test/v1/tools/rtc", "new-secret")
            lines = env_file.read_text(encoding="utf-8").splitlines()
            self.assertIn("# keep", lines)
            self.assertIn("LIVE_STAGE_PORT=9000", lines)
            self.assertIn("VOICE_ENGINE=xknot", lines)
            self.assertIn("VOICE_URI=wss://example.test/v1/tools/rtc", lines)
            self.assertEqual(lines.count("VOICE_TOKEN=new-secret"), 1)
            self.assertFalse(any("old" in line or "duplicate" in line for line in lines))
            self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)

    def test_get_config_never_returns_token(self):
        env = {
            "VOICE_ENGINE": "xknot",
            "VOICE_URI": "wss://example.test/v1/tools/rtc?token=do-not-return",
            "VOICE_TOKEN": "do-not-return",
        }
        with patch.dict(os.environ, env):
            response = rtc_config.get_rtc_config(None)
        data = json.loads(response.body)
        self.assertEqual(data["uri"], "wss://example.test/v1/tools/rtc")
        self.assertTrue(data["has_token"])
        self.assertNotIn(b"do-not-return", response.body)

    def test_get_config_scrubs_token_nested_in_another_parameter(self):
        env = {
            "VOICE_ENGINE": "xknot",
            "VOICE_URI": "http://127.0.0.1:1/v1/tools/rtc?features=assist,clock?token=do-not-return",
            "VOICE_TOKEN": "do-not-return",
        }
        with patch.dict(os.environ, env):
            response = rtc_config.get_rtc_config(None)
        data = json.loads(response.body)
        self.assertEqual(data["uri"], "http://127.0.0.1:1/v1/tools/rtc")
        self.assertNotIn(b"do-not-return", response.body)

    def test_post_config_schedules_restart(self):
        saved = []

        class Request:
            async def json(self):
                return {"uri": "wss://example.test/v1/tools/rtc", "token": "secret"}

        with patch.object(rtc_config, "_write_env",
                          lambda uri, token: saved.append((uri, token))):
            response = asyncio.run(rtc_config.post_rtc_config(Request()))
        data = json.loads(response.body)
        self.assertEqual(response.status, 200)
        self.assertTrue(data["ok"] and data["restarting"])
        self.assertEqual(saved, [("wss://example.test/v1/tools/rtc", "secret")])


if __name__ == "__main__":
    unittest.main()
