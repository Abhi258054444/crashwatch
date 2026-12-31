"""Google Cloud CLI for a Mac that has none, with the Python it needs. Everything stays in CrashWatch's own folder."""
import glob
import hashlib
import http.client
import os
import platform
import shutil
import subprocess
import tempfile
import urllib.request

from . import store

GOOGLE = "https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/google-cloud-cli-596.0.2-darwin-%s.tar.gz"
# Apple's own Python is too old for Google's tool. This is its makers' own server: some networks block GitHub's downloads.
PYTHON = "https://releases.astral.sh/github/python-build-standalone/releases/download/20261215/cpython-3.13.18%%2B20261215-%s-apple-darwin-install_only_stripped.tar.gz"
# Address, SHA-256 and size. A new version needs all three.
FILES = {
    "arm64": [(GOOGLE % "arm", "eed9504e0197f6cd0c49269ddd6118a2dbc0318dcea1aa7596aa108194034be0", 55621367),
              (PYTHON % "aarch64", "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8", 22986874)],
    "x86_64": [(GOOGLE % "x86_64", "0c09479e1eb3b3ca53ec423d8c2e7f03ee92bee34b5a068f82dcce2f4d7c2cc4", 55715459),
               (PYTHON % "x86_64", "f42a1c210e73a27dcbecb5bafc0ef6733b5d9f2606c73fc714ecef3e3428cfc0", 22515558)],
}
SPACE = 10 ** 9


class ToolsError(Exception):
    pass


def folder():
    """Where the installed tools are, or ""."""
    path = os.path.join(store.place(), "tools")
    return path if all(os.path.exists(os.path.join(path, p)) for p in ("google-cloud-sdk/bin/gcloud", "python/bin/python3")) else ""


def install(progress, files=None):
    """Downloads, checks and unpacks the tools. `progress` gets the percentage."""
    files, home = files or FILES.get(platform.machine(), FILES["x86_64"]), store.home()
    if shutil.disk_usage(home).free < SPACE:
        raise ToolsError("There is not enough free space on this Mac. 1 GB is needed. Free some space, then try again.")
    for left in glob.glob(os.path.join(glob.escape(home), "tools-new-*")):  # from an install that was stopped
        shutil.rmtree(left, ignore_errors=True)
    new = tempfile.mkdtemp(prefix="tools-new-", dir=home)
    try:
        done, total = 0, sum(size for _, _, size in files)
        for url, digest, _ in files:
            archive, found = os.path.join(new, "download"), hashlib.sha256()
            # The server of the Python files refuses the name that Python sends by itself.
            request = urllib.request.Request(url, headers={"User-Agent": "download-tool/1.0"})
            with urllib.request.urlopen(request, timeout=30) as reply, open(archive, "wb") as f:
                for part in iter(lambda: reply.read(1 << 18), b""):
                    f.write(part)
                    found.update(part)
                    done += len(part)
                    progress(min(100, done * 100 // total))
            if found.hexdigest() != digest:
                raise ToolsError("The download was not complete or not the right file. Try again.")
            subprocess.run(["/usr/bin/tar", "-xzf", archive, "-C", new], check=True, capture_output=True, stdin=subprocess.DEVNULL)
            os.remove(archive)
        place = os.path.join(home, "tools")
        shutil.rmtree(place, ignore_errors=True)
        os.rename(new, place)
    except (OSError, http.client.HTTPException) as e:
        full = getattr(e, "errno", None) == 28
        raise ToolsError("The disk is full. Free some space, then try again." if full else
                         "The download failed. Check the internet connection, then try again.") from None
    except subprocess.CalledProcessError:
        raise ToolsError("The download could not be unpacked. Try again.") from None
    finally:
        shutil.rmtree(new, ignore_errors=True)
