import os
import unittest
from unittest.mock import patch

from app.config import ChatHistorySettings, UploadSettings, chat_timeout_seconds


class ConfigurationTests(unittest.TestCase):
    def test_chat_timeout_configuration(self) -> None:
        for value in ['', '0', '-1', 'invalid', 'nan', 'inf']:
            with self.subTest(value=value), patch.dict(os.environ, {'OLLAMA_CHAT_TIMEOUT_SECONDS': value}):
                with self.assertRaises(ValueError):
                    chat_timeout_seconds()
        with patch.dict(os.environ, {'OLLAMA_CHAT_TIMEOUT_SECONDS': '600'}):
            self.assertEqual(chat_timeout_seconds(), 600)

    def test_invalid_history_configuration_is_rejected(self) -> None:
        for key in ['CHAT_HISTORY_MAX_EXCHANGES', 'CHAT_HISTORY_MAX_CHARS']:
            for value in ['0', '-1', 'invalid']:
                with self.subTest(key=key, value=value), patch.dict(os.environ, {key: value}):
                    with self.assertRaises(ValueError):
                        ChatHistorySettings.from_environment()

    def test_upload_settings_validate_configuration(self) -> None:
        for value in ['', '0', '-1', 'bad']:
            with self.subTest(value=value), patch.dict(os.environ, {'MAX_UPLOAD_SIZE_MB': value}):
                with self.assertRaises(ValueError):
                    UploadSettings.from_environment()
        with patch.dict(os.environ, {'UPLOAD_DIR': ' '}), self.assertRaises(ValueError):
            UploadSettings.from_environment()
