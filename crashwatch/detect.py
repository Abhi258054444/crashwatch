"""Finds an app's name, Firebase IDs and own code packages from its project folder. Read-only."""
import glob
import json
import os
import plistlib
import re
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError

SKIP = {"build", "Pods", "node_modules", "DerivedData", "Carthage", "SourcePackages"}
ANDROID_NS = "{http://schemas.android.com/apk/res/android}"
NO_FIREBASE = "No Firebase config file found in this folder"


class DetectError(Exception):
    pass


def _walk(root):
    def denied(error):
        if isinstance(error, PermissionError) and error.filename == root:
            raise DetectError("CrashWatch is not allowed to read this folder. Move the project out of Desktop, Documents or Downloads, "
                              "or allow it in System Settings, Privacy & Security, Files and Folders.")

    def worktree(path):
        git = os.path.join(path, ".git")
        return os.path.isfile(git) and "/worktrees/" in _read(git)

    for here, dirs, files in os.walk(root, onerror=denied):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith(".") and not worktree(os.path.join(here, d)))
        yield here, dirs, files


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def detect(folder: str) -> dict:
    folder = os.path.expanduser(folder.strip())
    if not os.path.isdir(folder):
        raise DetectError("This folder does not exist: " + folder)
    modules, plists, projects = [], [], []
    for here, dirs, files in _walk(folder):
        for g in ("build.gradle", "build.gradle.kts"):
            if g in files and os.path.isdir(os.path.join(here, "src")) | ("google-services.json" in files):
                modules.append(os.path.join(here, g))
        if "GoogleService-Info.plist" in files:
            plists.append(os.path.join(here, "GoogleService-Info.plist"))
        projects += [os.path.join(here, d) for d in dirs if d.endswith(".xcodeproj")]
    problems, found = [], []
    for gradle in modules:
        found += _android(gradle, problems)
    if found:
        return {"platform": "android", "candidates": found}
    found = _ios(folder, plists, projects)
    if found:
        return {"platform": "ios", "candidates": found}
    raise DetectError(problems[0] if problems else NO_FIREBASE)


# ---------- Android ----------

def _strip_comments(text):
    pattern = r'("(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\')|//[^\n]*|/\*.*?\*/'
    return re.sub(pattern, lambda m: m.group(1) or "", text, flags=re.S)


def _block(text, name):
    m = re.search(r"\b%s\s*\{" % re.escape(name), text)
    return _body(text, m.end()) if m else ""


def _body(text, start):
    depth = 1
    for i in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if not depth:
            return text[start:i]
    return text[start:]


def _value(text, key, whole=""):
    m = re.search(r"\b%s\s*=?\s*\(?\s*[\"']([^\"']+)[\"']" % key, text)
    if m:
        return m.group(1)
    m = re.search(r"\b%s\s*=?\s*\(?\s*(\w+)\s*\)?\s*(?:[;}\n]|$)" % key, text)
    return _resolve(whole or text, m.group(1)) if m else ""


def _resolve(text, value, depth=0):
    if depth > 5:
        return ""
    if re.fullmatch(r"\d+", value):
        return value

    def look(name):
        m = re.search(r"\b(?:def|val|var|int|String)\s+%s\s*=\s*([^\n;]+)" % re.escape(name), text)
        return _resolve(text, m.group(1).strip(), depth + 1) if m else ""

    if re.fullmatch(r"\w+", value):
        return look(value)
    if value[:1] in "\"'" and value[-1:] == value[:1]:
        body = re.sub(r"\$\{?(\w+)\}?", lambda m: look(m.group(1)) or "?", value[1:-1])
        return "" if "?" in body else body
    return ""


def _flavors(text):
    body, out, i = _block(text, "productFlavors"), [], 0
    head = re.compile(r"(?:(?:create|register|getByName)\s*\(\s*[\"'](\w+)[\"']\s*\)|(\w+))\s*\{")
    while True:
        m = head.search(body, i)
        if not m:
            return out
        inner = _body(body, m.end())
        out.append((m.group(1) or m.group(2), inner))
        i = m.end() + len(inner) + 1


def _android(gradle, problems):
    module = os.path.dirname(gradle)
    text = _strip_comments(_read(gradle))
    default = _block(text, "defaultConfig")
    base = _value(default, "applicationId", text)
    variants = [(n, _value(b, "applicationId", text) or (base + _value(b, "applicationIdSuffix") if base else ""))
                for n, b in _flavors(text)]
    variants = [v for v in variants if v[1]] or ([("", base)] if base else [])
    code = own_code(module)
    out = []
    every = sorted(p for p in glob.glob(os.path.join(glob.escape(module), "src", "**", "google-services.json"), recursive=True))
    if not variants:
        for path in [os.path.join(module, "google-services.json")] + every:
            out += [c for c in _all_apps(path, code) if c["appId"] not in [o["appId"] for o in out]]
        return out
    for variant, package in variants:
        ids = None
        paths = [os.path.join(module, "src", variant, "google-services.json")] if variant else []
        paths += [os.path.join(module, "google-services.json"), os.path.join(module, "src", "google-services.json"),
                  os.path.join(module, "src", "release", "google-services.json")] + every
        existing = [p for p in paths if os.path.isfile(p)]
        for path in existing:
            ids = ids or _firebase_ids(path, package)
        if ids:
            out.append({"name": _android_name(module, variant) or package, "identity": package, "projectId": ids[0],
                        "appId": ids[1], "ownCode": code, "variant": variant})
        elif existing:
            problems.append("The Firebase config file in this folder does not contain the package " + package)
    return out


def _all_apps(path, code):
    """Used when the package cannot be read from Gradle: the user picks from the apps in the Firebase file."""
    try:
        data = json.loads(_read(path))
        return [{"name": c["client_info"]["android_client_info"]["package_name"], "identity": c["client_info"]["android_client_info"]["package_name"],
                 "projectId": data["project_info"]["project_id"], "appId": c["client_info"]["mobilesdk_app_id"], "ownCode": code, "variant": ""}
                for c in data["client"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _firebase_ids(path, package):
    try:
        data = json.loads(_read(path))
        for client in data["client"]:
            info = client["client_info"]
            if info.get("android_client_info", {}).get("package_name") == package:
                return data["project_info"]["project_id"], info["mobilesdk_app_id"]
    except (ValueError, KeyError, TypeError):
        pass
    return None


def _android_name(module, variant):
    label = "@string/app_name"
    try:
        app = ET.parse(os.path.join(module, "src/main/AndroidManifest.xml")).getroot().find("application")
        label = app.get(ANDROID_NS + "label") or label
    except (OSError, ET.ParseError, AttributeError):
        pass
    strings = {}
    for source in ["main"] + ([variant] if variant else []):
        values = os.path.join(module, "src", source, "res", "values")
        for name in sorted(os.listdir(values)) if os.path.isdir(values) else []:
            if name.endswith(".xml"):
                try:
                    for node in ET.parse(os.path.join(values, name)).getroot().iter("string"):
                        strings[node.get("name")] = "".join(node.itertext()).strip()
                except ET.ParseError:
                    continue
    for _ in range(5):
        if not label.startswith("@string/"):
            break
        label = strings.get(label[8:], "")
    return "" if "${" in label else label.replace("\\'", "'").strip('"')


def own_code(module):
    found = set()
    for kind in ("java", "kotlin"):
        root = os.path.join(module, "src", "main", kind)
        if os.path.isdir(root):
            found.update(_packages(root, []))
    return sorted(found)


def _packages(path, parts):
    names = os.listdir(path)
    dirs = sorted(n for n in names if os.path.isdir(os.path.join(path, n)) and not n.startswith("."))
    has_code = any(n.endswith((".java", ".kt")) for n in names)
    if parts and (has_code or (len(parts) >= 2 and len(dirs) != 1) or not dirs):
        return [".".join(parts)]
    return [p for d in dirs for p in _packages(os.path.join(path, d), parts + [d])]


# ---------- iOS ----------

def _ios(folder, plists, projects):
    targets = [t for p in projects for t in _targets(p)]
    out, seen = [], set()
    for path in plists:
        try:
            with open(path, "rb") as f:
                data = plistlib.load(f)
            identity, project, app_id = data["BUNDLE_ID"], data["PROJECT_ID"], data["GOOGLE_APP_ID"]
        except (KeyError, ValueError, ExpatError, plistlib.InvalidFileException):
            continue
        if app_id in seen:
            continue
        seen.add(app_id)
        target = next((t for t in targets if t["bundle"] == identity), None)
        name = (target or {}).get("name") or identity.split(".")[-1]
        module = (target or {}).get("module")
        out.append({"name": name, "identity": identity, "projectId": project, "appId": app_id,
                    "ownCode": [module] if module else [], "variant": (target or {}).get("target", "")})
    return out


def _targets(project):
    try:
        text = _read(os.path.join(project, "project.pbxproj"))
    except OSError:
        return []
    objects = {}
    for m in re.finditer(r"(\w+)\s*(?:/\*[^*]*\*/)?\s*=\s*\{\s*isa = (\w+);", text):
        objects[m.group(1)] = (m.group(2), _body(text, m.end()))

    def setting(body, key):
        m = re.search(r"\b%s\s*=\s*(\"(?:\\.|[^\"])*\"|[^;]+);" % key, body)
        return m.group(1).strip().strip('"') if m else ""

    out = []
    for kind, body in objects.values():
        if kind != "PBXNativeTarget":
            continue
        target = setting(body, "name")
        listing = objects.get(setting(body, "buildConfigurationList").split(" ")[0], ("", ""))[1]
        for config in re.findall(r"(\w+)\s*/\*", listing.split("buildConfigurations", 1)[-1].split(")")[0]):
            build = objects.get(config, ("", ""))[1]
            values = {"TARGET_NAME": target}

            def expand(value):
                for _ in range(5):
                    value = re.sub(r"\$[({](\w+)(?::\w+)?[)}]", lambda m: values.get(m.group(1), ""), value)
                return value.strip()

            values["PRODUCT_NAME"] = setting(build, "PRODUCT_NAME") or target
            product = expand(values["PRODUCT_NAME"])
            name = setting(build, "INFOPLIST_KEY_CFBundleDisplayName")
            info = os.path.join(os.path.dirname(project), expand(setting(build, "INFOPLIST_FILE")))
            if not name and os.path.isfile(info):
                try:
                    with open(info, "rb") as f:
                        plist = plistlib.load(f)
                    name = plist.get("CFBundleDisplayName") or plist.get("CFBundleName") or ""
                except (ValueError, ExpatError, plistlib.InvalidFileException):
                    pass
            module = expand(setting(build, "PRODUCT_MODULE_NAME")) or product
            out.append({"target": target, "bundle": expand(setting(build, "PRODUCT_BUNDLE_IDENTIFIER")),
                        "name": expand(name) or product, "module": re.sub(r"\W", "_", module)})
    return out
