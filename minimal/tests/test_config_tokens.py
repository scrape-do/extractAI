"""The service tokens are read from the environment first, then from the .env file, as .env.example and the README
say. Before 18 Dec 2026 a token written only in .env was ignored, and /v1/parse then ran without auth."""
import importlib
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _testenv  # noqa: E402,F401  (AP_DATA_DIR and AP_ENV_FILE = temp files, never the real ones)

from core import config, secrets_env  # noqa: E402

TOKENS = ("SDOAI_API_TOKEN", "SDOAI_ADMIN_TOKEN")


def _reload():
    secrets_env._cache.clear()
    importlib.reload(secrets_env)
    importlib.reload(config)


class TokensFromEnvFile(unittest.TestCase):
    def _read(self, env_text, environ):
        fd, path = tempfile.mkstemp(prefix="sdoai-tokens-", suffix=".env")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(env_text)
        self.addCleanup(os.remove, path)
        env = {k: v for k, v in os.environ.items() if k not in TOKENS}
        env.update(environ)
        env["AP_ENV_FILE"] = path
        with mock.patch.dict(os.environ, env, clear=True):
            _reload()
            return config.API_TOKEN, config.ADMIN_TOKEN

    def tearDown(self):
        _reload()  # back to the run's own environment and empty test .env

    def test_tokens_in_env_file_only(self):
        self.assertEqual(self._read("SDOAI_API_TOKEN=file-api\nSDOAI_ADMIN_TOKEN='file-admin'\n", {}),
                         ("file-api", "file-admin"))

    def test_environment_wins_over_env_file(self):
        self.assertEqual(self._read("SDOAI_API_TOKEN=file-api\n", {"SDOAI_API_TOKEN": "env-api"}), ("env-api", ""))

    def test_no_token_anywhere_means_no_auth(self):
        self.assertEqual(self._read("SDOAI_API_TOKEN=\n", {}), ("", ""))


if __name__ == "__main__":
    unittest.main()
