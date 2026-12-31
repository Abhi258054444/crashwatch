"""Tests must never touch real saved data, even from a thread that outlives its test."""
import atexit
import os
import shutil
import tempfile

_safe = tempfile.mkdtemp(prefix="crashwatch-tests-")
os.environ["CRASHWATCH_HOME"] = _safe
atexit.register(shutil.rmtree, _safe, True)
