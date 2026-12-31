"""Starts, lists and stops yok runs. No other module runs the yok command."""
import contextlib
import functools
import json
import os
import re
import signal
import subprocess
import tempfile

from . import firebase, store

WORKFLOW = os.path.join(os.path.dirname(os.path.abspath(__file__)), "workflows", "crash-solve.yaml")
# The first yok that runs the steps in written order and refuses dependsOn.
WRITTEN_ORDER = (0, 0, 25)
# Seconds. A start takes longer, because yok first checks the project.
START_LIMIT, LIMIT = 120, 20
# yok's words when it is asked to stop a run too early (stopRun in its server/src/run.ts).
NO_SESSION = "not started its agent session yet"


class YokError(Exception):
    pass


class YokUnsure(YokError):
    """yok gave no clear answer. Its server works on by itself, so a run may exist or still appear."""


def ready(folder):
    """Why Solve is off for this code folder, or "" when it can be used."""
    if not folder or not os.path.isdir(folder):
        return "Add this app's code folder in Setup."
    if not os.path.isfile(os.path.join(folder, "orchestrate.config.yaml")):
        return "This project has no yok settings. Run yok init in it."
    return ""


def check(folder, limit=LIMIT):
    """What yok's own doctor says about this Mac and this folder. It ends with an error code when a check failed, so only the answer counts."""
    with tempfile.TemporaryDirectory() as own:
        code, out, err = _call(["doctor", "--json", "--workflow", _workflow(own)], limit, folder)
    try:
        found = json.loads(out)["results"]
    except (ValueError, KeyError, TypeError):
        found = None
    if not isinstance(found, list) or not all(isinstance(r, dict) and r.get("name") for r in found):
        raise YokError("yok's doctor could not be read. " + _words(code, out, err))
    return found


def start(folder, name, prompt):
    code, out, err = _call(["run", _workflow(os.path.join(store.place(), "workflow")), "--name", name, "--no-attach", "--no-open", "--learning", "false",
                            "--prompt", prompt], START_LIMIT, folder)
    if code:
        raise YokError("yok could not start the run. " + (_blocked(err) or _words(code, out, err)))
    run_id = re.search(r"^yok attach --run-id (\S+)", out, re.M)
    if not run_id:
        raise YokUnsure("yok's answer could not be read. " + _words(code, out, err))
    url = re.search(r"^view: (\S+)", out, re.M)
    return {"id": run_id.group(1), "url": url.group(1) if url else ""}


def runs():
    code, out, err = _call(["ls", "--all", "--json"], LIMIT)
    if code:
        raise YokError("yok could not list the runs. " + _words(code, out, err))
    try:
        found = json.loads(out)["runs"]
    except (ValueError, KeyError, TypeError):
        found = None
    if not isinstance(found, list) or not all(isinstance(run, dict) for run in found):
        raise YokError("yok's list of runs could not be read.")
    return found


def stop(run_id):
    code, out, err = _call(["stop", run_id], LIMIT)
    if code:
        raise YokError("yok could not stop the run. " + _words(code, out, err))


def _workflow(folder):
    """A copy of the workflow file in `folder`, in the form that the installed yok reads. An unreadable version counts as a new one."""
    try:
        words = _call(["--version"], LIMIT)[1]
    except YokUnsure as e:
        raise YokError(str(e)) from None  # nothing was started yet
    with open(WORKFLOW, encoding="utf-8") as f:
        text = f.read()
    # yok looks for ./skills in the app's project, so it gets the full path. A JSON string is valid in YAML too.
    text = re.sub(r"(?<= stage: )\./(\S+)", lambda m: json.dumps(os.path.join(os.path.dirname(WORKFLOW), m.group(1))), text)
    version = re.search(r"(\d+)\.(\d+)\.(\d+)", words)
    if not version or tuple(map(int, version.groups())) >= WRITTEN_ORDER:
        text = re.sub(r"^ +dependsOn: .*\n", "", text, flags=re.M)
    # A run reads its file again at every step, so the copy stays, always at the same place.
    path = os.path.join(folder, os.path.basename(WORKFLOW))
    try:
        os.makedirs(folder, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=folder, delete=False) as f:
            f.write(text)
        os.replace(f.name, path)
    except OSError as e:
        raise YokError("The workflow could not be written: %s" % e.strerror) from None
    return path


def _environment():
    """The first call starts yok's server, which keeps this environment for all agents. launchd's lacks the Android tools and Java."""
    env = firebase.environment()
    sdk = env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT") or os.path.expanduser("~/Library/Android/sdk")
    for name, folder in (("ANDROID_HOME", sdk), ("JAVA_HOME", env.get("JAVA_HOME") or _java())):
        if not env.get(name) and os.path.isdir(folder):
            env[name] = folder
    path = env["PATH"].split(os.pathsep)
    path += [p for p in (os.path.join(sdk, "platform-tools"), os.path.join(sdk, "emulator")) if p not in path and os.path.isdir(p)]
    return dict(env, PATH=os.pathsep.join(path))


@functools.lru_cache(maxsize=None)
def _java():
    """Java 17, as in the user's terminal. All Gradle versions of the projects (8.9 to 9.6) run with it."""
    try:
        # Without -F, java_home answers with another version when there is no 17.
        r = subprocess.run(["/usr/libexec/java_home", "-F", "-v", "17"], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _call(arguments, limit, folder=None):
    exe = firebase.tool("yok")
    if not exe:
        raise YokError("yok is not installed on this Mac.")
    # Files, not pipes: a program that yok leaves running would hold a pipe open and look like a slow yok.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            # Its own process group, because the installed yok is a script that starts a second program.
            process = subprocess.Popen([exe] + arguments, cwd=folder, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                       env=_environment(), start_new_session=True)
        except OSError:
            raise YokError("yok could not be started.") from None
        try:
            code = process.wait(limit)
        except subprocess.TimeoutExpired:
            raise YokUnsure("yok took too long.") from None
        finally:
            if process.returncode is None:
                # It may have ended just now, and then there is nothing left to kill.
                with contextlib.suppress(OSError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        return code, _read(out), _read(err)


def _read(file):
    file.seek(0)
    return file.read().decode("utf-8", "replace")


def _words(code, out, err):
    """The end of what yok said, where the reason is."""
    return (err.strip() or out.strip())[-600:] or "(exit %d)" % code


def _blocked(text):
    """Every check that blocked the start, each with its fixes. "" when yok was not blocked by its doctor."""
    found = re.search(r"^BLOCKED (.+)$", text, re.M)
    if not found:
        return ""
    names, checks = " %s " % found.group(1), []
    for line in text[found.end():].splitlines():
        name, colon, detail = line.partition(":")
        if checks and line.startswith("  fix: "):
            checks[-1][2].append(line[len("  fix: "):].strip())
        # Only a name from the BLOCKED line starts a check: a long detail may hold colons on later lines.
        elif colon and " %s " % name in names:
            checks.append([name, detail.strip(), []])
        elif checks and line.strip():
            name, detail, fixes = checks[-1]
            if fixes:
                fixes[-1] += " " + line.strip()
            else:
                checks[-1][1] = detail + " " + line.strip()
    return " ".join(_sentence("%s: %s" % (name, detail)) + (" " + _sentence("Fix: " + "; ".join(fixes)) if fixes else "")
                    for name, detail, fixes in checks)


def _sentence(text):
    return text if text.endswith(".") else text + "."
