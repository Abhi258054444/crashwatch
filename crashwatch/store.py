"""Saved data: small JSON files in the CrashWatch data folder."""
import json
import os
import tempfile
import threading
import time

_lock = threading.RLock()


def place() -> str:
    """The data folder, which may not exist yet."""
    return os.environ.get("CRASHWATCH_HOME") or os.path.expanduser("~/Library/Application Support/CrashWatch")


def home() -> str:
    path = place()
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _path(name: str) -> str:
    return os.path.join(home(), name + ".json")


def load(name: str, default):
    with _lock:
        path = _path(name)
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except ValueError:
            os.replace(path, "%s.damaged-%d" % (path, time.time()))
            return default


def save(name: str, value) -> None:
    with _lock:
        path = _path(name)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(value, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise


def update(name: str, default, change):
    """Read, change and save as one step, so parallel threads do not lose each other's edits."""
    with _lock:
        value = load(name, default)
        change(value)
        save(name, value)
        return value
