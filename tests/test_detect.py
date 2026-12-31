import json, os, plistlib, tempfile, unittest
from crashwatch import detect

GRADLE = '''
def appVersion = 170
android {
    defaultConfig { applicationId "com.example.demo" }
    productFlavors {
        // applicationId "com.wrong.comment"
        V1 { applicationId "com.example.demo"
             manifestPlaceholders = [ p: 'x' ] }
        V2 { applicationId "com.sample.demo" }
    }
}
'''
def services(*pairs):
    return json.dumps({"project_info": {"project_id": "proj"}, "client": [
        {"client_info": {"mobilesdk_app_id": a, "android_client_info": {"package_name": p}}} for p, a in pairs]})

class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.root = os.path.join(t.name, "my project"); os.makedirs(self.root)
    def put(self, path, text):
        f = os.path.join(self.root, path); os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "wb").write(text if isinstance(text, bytes) else text.encode())

class AndroidTest(Base):
    def app(self):
        self.put("app/build.gradle", GRADLE)
        many = [("com.other%d" % i, "id%d" % i) for i in range(27)] + [("com.example.demo", "RIGHT")]
        self.put("app/google-services.json", services(*many))
        self.put("app/src/V2/google-services.json", services(("com.sample.demo", "SECOND")))
        self.put("app/src/main/AndroidManifest.xml", '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:label="@string/app_name"/></manifest>')
        self.put("app/src/main/res/values/strings.xml", '<resources><string name="app_name">@string/brand</string><string name="brand">Demo Maker</string></resources>')
        self.put("app/src/V2/res/values/strings.xml", '<resources><string name="brand">Demo Two</string></resources>')
        self.put("app/src/main/java/com/ui/A.java", ""); self.put("app/src/main/java/com/core/B.java", "")
        self.put("app/build/google-services.json", services(("com.example.demo", "WRONG")))
        self.put(".worktrees/x/app/google-services.json", services(("com.example.demo", "WRONG")))
        self.put(".worktrees/x/app/build.gradle", GRADLE)

    def test_flavors_ids_names_and_code(self):
        self.app(); r = detect.detect(self.root)
        self.assertEqual(r["platform"], "android")
        self.assertEqual([(c["variant"], c["identity"], c["appId"], c["name"]) for c in r["candidates"]],
                         [("V1", "com.example.demo", "RIGHT", "Demo Maker"), ("V2", "com.sample.demo", "SECOND", "Demo Two")])
        self.assertEqual(r["candidates"][0]["ownCode"], ["com.core", "com.ui"])
        self.assertEqual(r["candidates"][0]["projectId"], "proj")

    def test_single_app_kotlin_dsl(self):
        self.put("app/build.gradle.kts", 'android { defaultConfig { applicationId = "com.acme.notes" } }')
        self.put("app/google-services.json", services(("com.acme.notes", "N")))
        self.put("app/src/main/java/com/acme/notes/ui/A.kt", ""); self.put("app/src/main/java/com/acme/notes/data/B.kt", "")
        c = detect.detect(self.root)["candidates"]
        self.assertEqual([(x["appId"], x["ownCode"], x["variant"]) for x in c], [("N", ["com.acme.notes"], "")])

    def test_release_folder_and_variable(self):
        self.put("app/build.gradle", 'def pkg = "com.a.b"\nandroid { defaultConfig { applicationId pkg } }'); self.put("app/src/release/google-services.json", services(("com.a.b", "R")))
        self.assertEqual(detect.detect(self.root)["candidates"][0]["appId"], "R")
    def test_unknown_package_offers_those_in_the_file(self):
        self.put("app/build.gradle", 'android { defaultConfig { applicationId Config.ID } }'); self.put("app/google-services.json", services(("com.a", "A"), ("com.b", "B")))
        self.assertEqual([c["identity"] for c in detect.detect(self.root)["candidates"]], ["com.a", "com.b"])
    def test_folder_not_allowed(self):
        os.chmod(self.root, 0); self.addCleanup(os.chmod, self.root, 0o700)
        with self.assertRaisesRegex(detect.DetectError, "not allowed"): detect.detect(self.root)
    def test_worktree_and_placeholder_label(self):
        self.app(); self.put("wt/.git", "gitdir: /x/.git/worktrees/wt"); self.put("wt/app/build.gradle", GRADLE); self.put("wt/app/google-services.json", services(("com.example.demo", "W")))
        self.put("app/src/main/AndroidManifest.xml", '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:label="${x}"/></manifest>')
        self.assertEqual([(c["appId"], c["name"]) for c in detect.detect(self.root)["candidates"]], [("RIGHT", "com.example.demo"), ("SECOND", "com.sample.demo")])
    def test_package_not_in_firebase_file(self):
        self.put("app/build.gradle", 'android { defaultConfig { applicationId "com.a.b" } }')
        self.put("app/google-services.json", services(("com.other", "X")))
        with self.assertRaisesRegex(detect.DetectError, "com.a.b"): detect.detect(self.root)

    def test_no_firebase_file(self):
        with self.assertRaisesRegex(detect.DetectError, "No Firebase config file found in this folder"): detect.detect(self.root)

class IosTest(Base):
    def test_ios(self):
        self.put("Notes/GoogleService-Info.plist", plistlib.dumps({"BUNDLE_ID": "com.acme.notes", "PROJECT_ID": "p", "GOOGLE_APP_ID": "1:2:ios:3"}))
        self.put("Pods/X/GoogleService-Info.plist", plistlib.dumps({"BUNDLE_ID": "bad", "PROJECT_ID": "p", "GOOGLE_APP_ID": "bad"}))
        self.put("Notes/Info.plist", plistlib.dumps({"CFBundleDisplayName": "$(PRODUCT_NAME)"}))
        self.put("Notes.xcodeproj/project.pbxproj", '''
/* Begin PBXNativeTarget section */
 T1 /* My Notes */ = { isa = PBXNativeTarget; buildConfigurationList = L1 /* x */; name = "My Notes"; };
/* End PBXNativeTarget section */
 C1 /* Release */ = { isa = XCBuildConfiguration; buildSettings = { INFOPLIST_FILE = Notes/Info.plist; PRODUCT_BUNDLE_IDENTIFIER = com.acme.notes; PRODUCT_NAME = "$(TARGET_NAME)"; }; name = Release; };
 L1 /* list */ = { isa = XCConfigurationList; buildConfigurations = ( C1 /* Release */, ); };
''')
        r = detect.detect(self.root)
        self.assertEqual(r["platform"], "ios"); self.assertEqual(len(r["candidates"]), 1)
        c = r["candidates"][0]
        self.assertEqual((c["name"], c["identity"], c["projectId"], c["appId"], c["ownCode"]), ("My Notes", "com.acme.notes", "p", "1:2:ios:3", ["My_Notes"]))
