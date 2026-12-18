"""Imported first by every test module: the tests' data folder (AP_DATA_DIR) is a fresh temp folder, never ./data,
and it is removed when the run ends. A run with AP_DATA_DIR already set keeps that value."""
import atexit
import os
import shutil
import tempfile

if not os.environ.get("AP_DATA_DIR"):
    _d = tempfile.mkdtemp(prefix="sdoai-tests-")
    os.environ["AP_DATA_DIR"] = _d
    atexit.register(shutil.rmtree, _d, True)

# Tests never read a developer's real .env: secrets (the service tokens included) come from an empty file unless a
# test sets AP_ENV_FILE itself.
if not os.environ.get("AP_ENV_FILE"):
    _fd, _e = tempfile.mkstemp(prefix="sdoai-tests-", suffix=".env")
    os.close(_fd)
    os.environ["AP_ENV_FILE"] = _e
    atexit.register(lambda p=_e: os.path.exists(p) and os.remove(p))
