"""CrashWatch's own copy of one branch. The user's project folder and its git data are only read."""
import datetime
import glob
import hashlib
import os
import re
import shutil
import subprocess

from . import store
from .detect import _block, _resolve, _strip_comments
from .firebase import environment, tool


class MirrorError(Exception):
    pass


def _git(folder, *args, timeout=60):
    env = environment(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_LFS_SKIP_SMUDGE="1",
                      GIT_SSH_COMMAND="ssh -oBatchMode=yes -oConnectTimeout=15")
    try:
        r = subprocess.run([tool("git") or "git", "-C", folder] + list(args), capture_output=True, text=True, errors="replace",
                           env=env, timeout=timeout, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def branches(folder):
    """The names of all local and fetched branches, without the remote's name."""
    found = _git(folder, "for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes", timeout=10) or ""
    return {re.sub(r"^refs/(heads|remotes/[^/]+)/", "", line) for line in found.splitlines()}


def main_branch(folder):
    """The branch that the project calls its main one, for the form of a new app."""
    head = (_git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", timeout=10) or "").strip()
    if "/" in head:
        return head.split("/", 1)[1]
    found = branches(folder)
    return "main" if "main" in found and "master" not in found else "master"


def update(app: dict) -> dict:
    branch = app.get("branch") or "master"
    if branch.startswith("-") or not re.fullmatch(r"[\w./-]+", branch) or ".." in branch:
        raise MirrorError("This is not a valid branch name: " + branch)
    key = hashlib.sha256((app["id"] + "\n" + app["folder"] + "\n" + branch).encode()).hexdigest()[:16]
    base = os.path.join(store.home(), "code")
    copy = os.path.join(base, key)
    os.makedirs(base, exist_ok=True)
    if _git(copy, "rev-parse", "--git-dir") != ".git":
        shutil.rmtree(copy, ignore_errors=True)
        os.makedirs(copy)
        _git(copy, "init", "-q", "--template=")
    for lock in glob.glob(os.path.join(glob.escape(copy), ".git", "**", "*.lock"), recursive=True):
        os.unlink(lock)  # left by an update that was cut off; updates of one copy never overlap
    before = _git(copy, "rev-parse", "-q", "--verify", "HEAD")
    top = _git(app["folder"], "rev-parse", "--show-toplevel") if os.path.isdir(app["folder"]) else None
    fresh = False
    if top:
        remote = _git(top, "config", "--get", "branch.%s.remote" % branch) or "origin"
        url = _git(top, "remote", "get-url", remote)
        if url and url.startswith("."):
            url = os.path.join(top, url)
        fresh = bool(url) and _fetch(copy, url, "refs/heads/" + branch)
        if not fresh:
            local = _fetch(copy, "file://" + top, "refs/remotes/%s/%s" % (remote, branch)) or \
                (not url and _fetch(copy, "file://" + top, "refs/heads/" + branch))
            if local and before and _time(copy, "FETCH_HEAD") < _time(copy, before):
                _git(copy, "update-ref", "refs/crashwatch/code", before)
        prefix = _git(app["folder"], "rev-parse", "--show-prefix") or ""
        _git(copy, "config", "crashwatch.prefix", prefix or ".")
    commit = _git(copy, "rev-parse", "-q", "--verify", "refs/crashwatch/code")
    if not commit:
        raise MirrorError("The branch '%s' could not be read. Check the project folder and branch name in Setup." % branch)
    if commit != before and _git(copy, "checkout", "-q", "--force", "--detach", commit, timeout=300) is None:
        raise MirrorError("CrashWatch could not prepare its copy of '%s'. Check free disk space." % branch)
    if before and commit != before:
        _git(copy, "reflog", "expire", "--expire=now", "--all")
        _git(copy, "gc", "-q", "--prune=now", timeout=300)
    prefix = _git(copy, "config", "--get", "crashwatch.prefix") or "."
    path = os.path.normpath(os.path.join(copy, prefix))
    if not os.path.isdir(path):
        raise MirrorError("The folder '%s' does not exist on the branch '%s'." % (prefix, branch))
    date = datetime.datetime.fromtimestamp(_time(copy, commit)).astimezone().isoformat()
    return {"path": path, "commit": commit, "date": date, "version": version(path, app), "stale": not fresh, "branch": branch}


def _fetch(copy, url, ref):
    done = _git(copy, "fetch", "-q", "--no-tags", "--depth", "1", "--", url, "+%s:refs/crashwatch/code" % ref, timeout=300)
    return done is not None


def _time(copy, ref):
    return int(_git(copy, "log", "-1", "--format=%ct", ref) or 0)


def _files(path):
    return (_git(path, "ls-files", "-z") or "").split("\0")


def version(path, app):
    """Version name and number written in the project, or empty strings when they cannot be worked out."""
    out = {"name": "", "code": ""}
    if app.get("platform") == "ios":
        for f in _files(path):
            if f.endswith("project.pbxproj"):
                text = _read(path, f)
                for key, setting in (("name", "MARKETING_VERSION"), ("code", "CURRENT_PROJECT_VERSION")):
                    m = re.search(r"\b%s = \"?([\w.]+)\"?;" % setting, text)
                    out[key] = out[key] or (m.group(1) if m else "")
        return out
    for f in _files(path):
        if os.path.basename(f) in ("build.gradle", "build.gradle.kts"):
            text = _strip_comments(_read(path, f))
            if "applicationId" not in text:
                continue
            blocks = [_block(_block(text, "productFlavors"), app["variant"])] if app.get("variant") else []
            for block in blocks + [_block(text, "defaultConfig")]:
                for key, word in (("name", "versionName"), ("code", "versionCode")):
                    m = re.search(r"\b%s\s*=?\s*([^\n;}]+)" % word, block)
                    out[key] = out[key] or (_resolve(text, m.group(1).strip()) if m else "")
            break
    return out


def inside(path, name):
    """Full path of a file in the copy, or None when it is missing or points outside."""
    root, full = os.path.realpath(path), os.path.realpath(os.path.join(path, name))
    return full if full.startswith(root + os.sep) and os.path.isfile(full) else None


def _read(path, name):
    full = inside(path, name)
    if not full:
        return ""
    with open(full, encoding="utf-8", errors="replace") as f:
        return f.read()


def snippet(path, file, line, symbol="", around=6):
    if not file or not line:
        return None
    names = [f for f in _files(path) if os.path.basename(f) == os.path.basename(file)]
    folder = "/".join(re.split(r"[.$]", symbol)[:-1])

    def score(name):
        d = os.path.dirname(name)
        parts = folder.split("/")
        return max([n for n in range(len(parts) + 1) if n and d.endswith("/".join(parts[:n]))] or [0])

    if not names:
        return None
    name = max(names, key=score)
    lines = _read(path, name).splitlines()
    if line > len(lines):
        return None
    start = max(1, line - around)
    return {"path": name, "start": start, "crashLine": line, "lines": [x[:300] for x in lines[start - 1:line + around]]}
