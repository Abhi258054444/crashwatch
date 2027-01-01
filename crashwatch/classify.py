"""Decides whose code a crash is in, and how important it is."""
import re

DEFAULT_LIMITS = {"highUsers": 5, "highCrashes": 10, "highSignalUsers": 3, "mediumUsers": 2, "mediumCrashes": 4}

ANDROID_LIBRARIES = [
    ("com.google.android.gms.ads", "AdMob"), ("com.google.android.gms", "Play Services"), ("com.google.firebase", "Firebase"),
    ("com.android.billingclient", "Play Billing"), ("com.google.android.play", "Play Core"), ("androidx.media3", "Media3"),
    ("com.google.android.exoplayer2", "ExoPlayer"), ("com.google.android.material", "Material"), ("androidx", "AndroidX"),
    ("com.bumptech.glide", "Glide"), ("com.squareup.picasso", "Picasso"), ("okhttp3", "OkHttp"), ("com.squareup.okhttp", "OkHttp"),
    ("retrofit2", "Retrofit"), ("com.android.volley", "Volley"), ("com.google.gson", "Gson"), ("com.facebook", "Meta SDK"),
    ("com.applovin", "AppLovin"), ("com.ironsource", "ironSource"), ("com.unity3d", "Unity"), ("com.airbnb.lottie", "Lottie"),
    ("io.reactivex", "RxJava"), ("com.onesignal", "OneSignal"), ("io.sentry", "Sentry"), ("kotlinx", "Kotlin libraries"),
    ("kotlin", "Kotlin")]
ANDROID_SYSTEM = ["android", "java", "javax", "dalvik", "libcore", "sun", "com.android"]
IOS_LIBRARIES = [("GoogleMobileAds", "AdMob"), ("Firebase", "Firebase"), ("GoogleUtilities", "Firebase"), ("Alamofire", "Alamofire"),
                 ("Kingfisher", "Kingfisher"), ("SDWebImage", "SDWebImage"), ("Lottie", "Lottie"), ("RealmSwift", "Realm"),
                 ("Realm", "Realm"), ("FBSDK", "Meta SDK"), ("RevenueCat", "RevenueCat"), ("AppLovin", "AppLovin"),
                 ("SnapKit", "SnapKit"), ("OneSignal", "OneSignal"), ("UnityFramework", "Unity")]
IOS_SYSTEM = ("libsystem", "libobjc", "libswift", "libdispatch", "libc++", "dyld", "UIKit", "Foundation", "CoreFoundation", "SwiftUI",
              "QuartzCore", "CoreGraphics", "CoreData", "CoreText", "CoreImage", "AVF", "AudioToolbox", "WebKit", "WebCore",
              "JavaScriptCore", "StoreKit", "Metal", "ImageIO", "CFNetwork", "Photos", "MapKit", "CoreLocation", "GraphicsServices",
              "FrontBoard", "AttributeGraph", "Combine", "Security", "Network")


DEBUG = ".debug.dylib"  # Xcode puts the app's code in this file for debug builds, not for the App Store
MOD_TOOLS = re.compile(r"(?<![\w])(hm\.mod\.|(cc\.bin|bin\.)mt\.|MX[./]Mods|com[./]GETMODPC)|lspatch|luckypatcher", re.I)
OPENING = {"ios": re.compile(r"_callInitializationDelegates|didFinishLaunching|willFinishLaunching"),
           "android": re.compile(r"\bActivityThread\.handleBindApplication\b")}  # runs once, when the app itself starts
MISSING_MOD = re.compile(r"(?:ClassNotFoundException|NoClassDefFoundError)\b.*?(?:^|[\s./])(?:get)?mod(?:s|z|apk|pc|ded)(?:$|[\s./;])", re.I)


def origin(issue, events, platform):
    """"mod", "debug" or "start" (crashed while the app was opening) when every record shows it, "maybe_mod" when only a part does, or "" for a normal crash."""
    title = issue.get("title", "")
    if platform == "ios":
        modules = [(e.get("blameFrame") or {}).get("library") or "" for e in events]
        if all(m.endswith(DEBUG) for m in modules) if modules else DEBUG + "]" in title:
            return "debug"
        return _start(events, platform)
    if MOD_TOOLS.search(title) or MOD_TOOLS.search(issue.get("subtitle", "")) or MISSING_MOD.search(issue.get("subtitle", "")):
        return "mod"
    found = [_has_mod_tool(e) for e in events]
    if found and all(found):
        return "mod"
    # The apps' own hidden names are plain letters, so accented ones come from someone else's tool.
    return "maybe_mod" if any(found) or not title.split(" - ")[-1].isascii() else _start(events, platform)


def _start(events, platform):
    return "start" if events and all(_opening(e, OPENING[platform]) for e in events) else ""


def _opening(event, sign):
    crashed = (event.get("exceptions") or []) + (event.get("errors") or []) + [t for t in event.get("threads") or [] if t.get("crashed")]
    return any(sign.search(f.get("symbol") or "") for part in crashed for f in part.get("frames") or [])


def _has_mod_tool(event):
    for part in (event.get("exceptions") or []) + (event.get("threads") or []):
        if MOD_TOOLS.search(part.get("exceptionMessage") or "") or any(MOD_TOOLS.search(f.get("symbol") or "") for f in part.get("frames") or []):
            return True
    return False


def _inside(symbol, package):
    return symbol == package or symbol.startswith((package + ".", package + "$"))


def own_modules(events):
    """The app's modules on iOS, as its crashes show them: the one that holds main, else the one Firebase calls the developer's."""
    frames = [f for e in events for part in ((e.get("exceptions") or []) + (e.get("errors") or []) + (e.get("threads") or [])) for f in (part or {}).get("frames") or [] if f]
    found = {f.get("library") or "" for f in frames if f.get("symbol") == "main"}
    if not found - {""}:
        blamed = [e.get("blameFrame") or {} for e in events]
        found = {f.get("library") or "" for f in blamed if f.get("owner") == "DEVELOPER" and not (f.get("file") or "<").startswith("<")}
        found = {m for m in found if not m.startswith(IOS_SYSTEM) and not any(m.startswith(name) for name, _ in IOS_LIBRARIES)}
    return sorted({m[:-len(DEBUG)] if m.endswith(DEBUG) else m for m in found} - {""})


def source(issue, event, own_code, platform):
    """`own_code` lists the app's packages or modules. None: an Android app gave none, so code that nobody here knows is the app's."""
    frame = (event or {}).get("blameFrame") or {}
    if platform == "ios":
        module = frame.get("library") or issue.get("title", "").split(" ")[0].strip("[]")
        if module.endswith(DEBUG):
            module = module[:-len(DEBUG)]
        if module in own_code:
            return {"kind": "own", "label": "App code"}
        for name, label in IOS_LIBRARIES:
            if module.startswith(name):
                return {"kind": "library", "label": label}
        if module.startswith(IOS_SYSTEM):
            return {"kind": "system", "label": "iOS"}
        return {"kind": "library", "label": module or "Unknown library"}
    symbol = frame.get("symbol") or issue.get("title", "").split(" - ")[-1]
    if any(_inside(symbol, p) for p in own_code or []):
        return {"kind": "own", "label": "App code"}
    for package, label in ANDROID_LIBRARIES:
        if _inside(symbol, package):
            return {"kind": "library", "label": label}
    if any(_inside(symbol, p) for p in ANDROID_SYSTEM):
        return {"kind": "system", "label": "Android"}
    if ".so" in (frame.get("library") or "") or (symbol and "." not in symbol):
        return {"kind": "system", "label": "Native code"}
    if own_code is None and symbol:
        return {"kind": "own", "label": "App code"}
    return {"kind": "library", "label": "Library"}


def priority(users, crashes, signals, kind, limits):
    urgent = "EARLY" in signals or "REGRESSED" in signals
    if users >= limits["highUsers"] or crashes >= limits["highCrashes"] or (urgent and users >= limits["highSignalUsers"]):
        return "HIGH"
    watch = "FRESH" in signals or "REPETITIVE" in signals
    if users >= limits["mediumUsers"] or crashes >= limits["mediumCrashes"] or (watch and kind == "own"):
        return "MEDIUM"
    return "LOW"


def sort_rows(rows):
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    return sorted(rows, key=lambda r: (order[r["priority"]], r["kind"] != "own", -r["users"], -r["crashes"]))
