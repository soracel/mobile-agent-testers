"""Offline checks at the local launcher, with stand-ins for the Mac and its tools."""
import json
import plistlib
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def runtime(version, *models, available=True):
    return {"identifier": "com.apple.CoreSimulator.SimRuntime.iOS-" + version.replace(".", "-"),
            "version": version, "isAvailable": available,
            "supportedDeviceTypes": [{"name": name, "identifier": "id." + name} for name in models]}


class LocalCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.activity = self.home / "unexpected"
        self.env = {"HOME": tmp.name, "PATH": str(self.bin), "PYTHONPATH": tmp.name,
                    "ANDROID_HOME": str(self.home / "sdk")}
        (self.home / "PIL").mkdir()
        (self.home / "PIL/__init__.py").touch()
        (self.home / "PIL/Image.py").touch()
        for name in ("bash", "ls", "grep"):
            executable = shutil.which(name)
            assert executable
            (self.bin / name).symlink_to(executable)
        for name in ("adb", "emulator", "aapt2", "java", "javac", "axe", "xcodebuild",
                     "pod", "node", "npm", "npx", "brew", "sdkmanager", "gh", "claude", "caffeinate"):
            self.tool(name)
        self.tool("uname", "-sm", "Darwin arm64")
        models = json.dumps({"models": [{"slug": "test-model", "input_modalities": ["text", "image"]}]})
        self.tool("codex", "login status", "Logged in using ChatGPT",
                  extra={"debug models": models, "debug models --bundled": models})
        self.tool("avdmanager", "list device -c", "Nexus 5\npixel_7")
        self.image = self.home / "sdk/system-images/android-34/google_apis/arm64-v8a/system.img"
        self.image.parent.mkdir(parents=True)
        self.image.write_bytes(b"system")
        self.compile_sdk = self.home / "sdk/platforms/android-36/android.jar"
        self.compile_sdk.parent.mkdir(parents=True)
        self.compile_sdk.write_bytes(b"android")
        self.ios(runtime("18.4.1", "iPhone 16", "iPhone 16 Pro"))

    def tool(self, name, args=None, output="", status=0, stderr=False, extra=None):
        path = self.bin / name
        body = "#!/bin/sh\n"
        body += ('if [ -n "$OPENAI_API_KEY$CODEX_API_KEY$CODEX_ACCESS_TOKEN$ANTHROPIC_API_KEY" ]; '
                 'then echo "credential leaked to $0" >> "$HOME/unexpected"; fi\n')
        commands = {} if args is None else {args: output}
        commands.update(extra or {})
        for args, output in commands.items():
            body += f'if [ "$*" = {shlex.quote(args)} ]; then\n'
            body += f'  echo {shlex.quote(output)} {" >&2" if stderr else ""}\n  exit {status}\nfi\n'
        body += 'echo "$0 $*" >> "$HOME/unexpected"\nexit 1\n'
        path.write_text(body)
        path.chmod(0o755)

    def ios(self, *runtimes, binary_platform="IOSSIMULATOR"):
        self.tool("xcrun", "simctl list -j runtimes", json.dumps({"runtimes": runtimes}),
                  extra={f"vtool -arch arm64 -show-build {self.home}/Demo.app/Demo":
                         f"cmd LC_BUILD_VERSION\n platform {binary_platform}"})

    def check(self, *args, model="codex:test-model", success=False):
        result = subprocess.run([sys.executable, str(ROOT / "scripts/local.py"), "check",
                                 "--model", model, *args], cwd=self.home, env=self.env,
                                capture_output=True, text=True, timeout=10)
        if self.activity.exists():
            self.fail("Unexpected build, device, model or setup activity: " + self.activity.read_text())
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, success, output)
        self.assertNotIn("Traceback", output)
        return output

    def test_exact_device_matches_include_an_installed_ios_patch(self):
        output = self.check("--android", "malik, grace", "--ios", "yuki,amira", success=True)
        for detail in ("malik", "grace", "pixel_7", "API 34", "yuki", "amira", "iPhone 16 Pro",
                       "iOS 18.4.1", "40 actions", "20 minutes", "runs/", "plaintext",
                       "screenshots", "text", "host blocking is off"):
            self.assertIn(detail, output)

    def test_invalid_personas_do_not_hide_missing_devices_on_either_platform(self):
        self.image.unlink()
        (self.image.parents[1] / "x86_64").mkdir()
        (self.image.parents[1] / "x86_64/system.img").touch()
        self.ios(runtime("18.5", "iPhone 16 Pro"), runtime("19.0", "iPhone 16"),
                 runtime("18.3", "iPhone 16", available=False),
                 runtime("18.2", "iPhone 16", available=True) | {"supportedArchitectures": ["x86_64"]})
        output = self.check("--android", "clara,missing,malik,layla", "--ios", "tom,anna,yuki")
        for detail in ("clara", "position 2 in --android", "tom", "anna", "pixel_6", "android-34", "arm64-v8a",
                       "android-33", "yuki", "iOS 18", "iPhone 16", "Xcode", "SDK Manager"):
            self.assertIn(detail, output)

    def test_only_an_unambiguous_successful_chatgpt_login_is_accepted(self):
        for status, login in [(0, "Logged in using an API key: SECRET"),
                              (0, "Unknown status. Sign in with ChatGPT"),
                              (1, "Logged in using ChatGPT"),
                              (0, "Logged in using ChatGPT\nLogged in using an API key: SECRET")]:
            with self.subTest(login=login):
                self.tool("codex", "login status", login, status, stderr=True)
                output = self.check("--ios", "yuki")
                self.assertIn("ChatGPT", output)
                self.assertIn("codex login", output)
                self.assertNotIn("SECRET", output)

    def test_local_model_needs_image_support_in_both_codex_catalogs(self):
        def inventory(slug):
            return json.dumps({"models": [{"slug": slug, "input_modalities": ["text", "image"]},
                                           {"slug": "text-only", "input_modalities": ["text"]}]})

        self.tool("codex", "login status", "Logged in using ChatGPT",
                  extra={"debug models": inventory("account-only"),
                         "debug models --bundled": inventory("bundled-only")})
        for selected in ("bundled-only", "account-only", "text-only"):
            with self.subTest(selected=selected):
                output = self.check("--android", "malik", model="codex:" + selected)
                self.assertIn("image", output)
                self.assertIn("codex debug models", output)

    def test_conflicting_billing_and_invalid_mission_settings_are_reported_together(self):
        self.env.update(OPENAI_API_KEY="SECRET", CODEX_API_KEY="SECRET", CODEX_ACCESS_TOKEN="SECRET",
                        ANTHROPIC_API_KEY="SECRET", CODEX_MAX_ACTIONS="-1", CODEX_TIMEOUT_MINUTES="1.5")
        output = self.check("--ios", "yuki", "--android", "anna", "--brief", "briefs/map.md",
                            model="codex: ")
        for detail in ("ChatGPT", "OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "codex:<model-id>",
                       "CODEX_MAX_ACTIONS", "CODEX_TIMEOUT_MINUTES", "brief", "android-30"):
            self.assertIn(detail, output)
        self.assertNotIn("SECRET", output)

    def test_reproduction_requires_a_readable_local_bug_report(self):
        args = ("--ios", "yuki", "--brief", "briefs/reproduce.md")
        self.assertIn("--bug-report", self.check(*args))
        self.env.update(CODEX_MAX_ACTIONS="12", CODEX_TIMEOUT_MINUTES="5")
        (self.home / "steps.txt").write_text("Private reproduction steps")
        output = self.check(*args, "--bug-report", "steps.txt", success=True)
        self.assertIn("12 actions, 5 minutes", output)
        self.assertNotIn("Private reproduction steps", output)

    def test_custom_brief_must_keep_the_standard_report(self):
        custom = self.home / "custom.md"
        args = ("--android", "malik", "--brief", str(custom))
        for content in (None, "", "SECRET Write only result.csv", "Follow AGENT_BRIEF.md but save only SECRET.csv",
                        "Follow AGENT_BRIEF.md. Write only report.md.",
                        "Follow AGENT_BRIEF.md.\n## Output:\n\n- `results.csv`",
                        "Follow AGENT_BRIEF.md. Submit only results.csv.",
                        "Follow AGENT_BRIEF.md but write results/private/report.md", (ROOT / "briefs/map.md").read_text(),
                        (ROOT / "briefs/repair.md").read_text()):
            if content is not None:
                custom.write_text(content)
            output = self.check(*args)
            self.assertIn("--brief", output)
            self.assertNotIn("SECRET", output)
        custom.write_text("Follow AGENT_BRIEF.md. Focus on the settings screen.")
        self.check(*args, success=True)

    def test_custom_mission_can_exercise_an_in_app_file_viewer(self):
        custom = self.home / "viewer.md"
        custom.write_text("Follow AGENT_BRIEF.md. Return to the PDF viewer and test search. Save a PDF to Favorites.")
        self.check("--ios", "yuki", "--brief", str(custom), success=True)

    def test_mac_and_device_tool_failures_are_listed_together(self):
        self.tool("uname", "-sm", "Darwin x86_64")
        (self.home / "PIL/Image.py").write_text("raise ImportError")
        for tool in ("adb", "emulator", "avdmanager", "aapt2", "axe", "xcrun", "codex"):
            (self.bin / tool).unlink()
        output = self.check("--ios", "yuki", "--android", "malik")
        for detail in ("Apple Silicon", "Pillow", "adb", "emulator", "avdmanager", "aapt2",
                       "axe", "xcrun", "codex login"):
            self.assertIn(detail, output)

    def test_missing_project_and_prebuilt_inputs_do_not_hide_each_other(self):
        output = self.check("--ios", "yuki", "--android", "malik", "--app-dir", "missing",
                            "--apk-path", "absent.apk")
        self.assertIn("--app-dir", output)
        self.assertIn("--apk-path", output)
        self.assertIn("readable", output)

    def test_prebuilt_apps_must_be_android_and_simulator_artifacts_and_skip_build_tools(self):
        for tool in ("node", "npm", "npx", "pod", "xcodebuild", "javac"):
            (self.bin / tool).unlink()
        apk = self.home / "app.apk"
        app = self.home / "Demo.app"
        apk.touch()
        app.mkdir()
        args = ("--ios", "yuki", "--android", "malik", "--apk-path", str(apk), "--ios-app-path", str(app))
        output = self.check(*args)
        self.assertIn("--apk-path", output)
        self.assertIn("--ios-app-path", output)
        with zipfile.ZipFile(apk, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"manifest")
        self.tool("aapt2", f"dump badging {apk}", "package: name='test.app'\nminSdkVersion:'30'")
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "test.app",
                                                       "CFBundleSupportedPlatforms": ["iPhoneSimulator"],
                                                       "CFBundleExecutable": "Demo"}))
        (app / "Demo").write_bytes(b"simulator executable")
        self.assertIn("--ios-app-path", self.check(*args))
        (app / "Demo").chmod(0o755)
        self.ios(runtime("18.1", "iPhone 16"), binary_platform="IOS")
        self.assertIn("--ios-app-path", self.check(*args))
        self.ios(runtime("18.1", "iPhone 16"))
        self.check(*args, success=True)

    def test_custom_build_needs_project_relative_output_and_is_never_run(self):
        args = ("--android", "malik", "--android-build", "echo SECRET > unexpected",
                "--ios", "yuki", "--ios-build", "echo SECRET > unexpected", "--app-dir", str(self.home))
        output = self.check(*args, "--ios-app-path", "../Other.app")
        self.assertIn("--apk-path", output)
        self.assertIn("--ios-app-path", output)
        self.assertIn("relative", output)
        self.assertNotIn("SECRET", output)
        self.check(*args, "--apk-path", "out/debug.apk", "--ios-app-path", "out/Sim.app", success=True)

    def test_demo_checks_both_build_toolchains_before_building(self):
        tools = ("node", "npm", "npx", "javac", "xcodebuild", "pod")
        for tool in tools:
            (self.bin / tool).unlink()
        output = self.check("--android", "malik", "--ios", "yuki")
        for tool in tools:
            self.assertIn(tool, output)

    def test_automatic_native_build_requires_the_selected_projects(self):
        args = ("--app-dir", str(self.home), "--android", "malik", "--ios", "yuki")
        output = self.check(*args)
        self.assertIn("gradlew", output)
        self.assertIn(".xcodeproj", output)
        (self.home / "gradlew").write_text("echo build > unexpected")
        (self.home / "Example.xcodeproj").mkdir()
        for tool in ("pod", "node", "npm", "npx"):
            (self.bin / tool).unlink()
        self.check(*args, success=True)

    def test_framework_prerequisites_follow_the_selected_platform(self):
        (self.bin / "npx").unlink()
        for filename, content, tools in (
            ("pubspec.yaml", "", ("flutter",)),
            ("package.json", '{"dependencies":{"react-native":"1"}}', ("android/gradlew",)),
            ("capacitor.config.ts", "", ("npx", "android/gradlew")),
            ("nativescript.config.ts", "", ("ns",)),
            ("build.gradle.kts", 'kotlin("multiplatform")', ("gradlew",)),
            ("Demo.csproj", "<UseMaui>true</UseMaui>", ("dotnet",)),
        ):
            with self.subTest(filename=filename):
                project = self.home / filename
                project.write_text(content)
                output = self.check("--app-dir", str(self.home), "--android", "malik")
                project.unlink()
                for tool in tools:
                    self.assertIn(tool, output)
                self.assertNotIn("xcodebuild", output)

    def test_maui_workloads_are_checked_without_installing_them(self):
        project = self.home / "Demo.csproj"
        project.write_text("<UseMaui>true</UseMaui><TargetFrameworks>net10.0-ios;net10.0-android</TargetFrameworks>")
        self.tool("dotnet", "workload list", "maui-ios 10.0.0")
        output = self.check("--app-dir", str(self.home), "--ios", "yuki", "--android", "malik")
        self.assertIn("maui-android", output)
        self.assertNotIn("maui-ios", output)
        self.check("--app-dir", str(self.home), "--ios", "yuki", success=True)

    def test_malformed_inventory_stops_the_selection_without_printing_raw_diagnostics(self):
        self.tool("xcrun", "simctl list -j runtimes",
                  '{"runtimes":[{"isAvailable":true,"diagnostic":"SECRET"}]}')
        output = self.check("--android", "malik", "--ios", "all")
        self.assertIn("xcrun simctl", output)
        self.assertNotIn("SECRET", output)

    def test_repeating_a_persona_option_cannot_drop_a_failed_check(self):
        output = self.check("--android", "anna", "--android", "malik", "--ios", "none")
        self.assertIn("android-30", output)
        self.assertIn("malik", output)

    def test_empty_download_is_not_a_usable_arm64_image(self):
        self.image.write_bytes(b"")
        output = self.check("--android", "malik")
        self.assertIn("android-34", output)
        self.assertIn("arm64-v8a", output)

    def test_wrong_android_abi_and_damaged_simulator_bundle_are_rejected_together(self):
        with zipfile.ZipFile(self.home / "app.apk", "w") as archive:
            archive.writestr("AndroidManifest.xml", b"manifest")
            archive.writestr("lib/x86_64/libexample.so", b"library")
        app = self.home / "Demo.app"
        app.mkdir()
        (app / "Info.plist").write_text("<plist><dict>")
        output = self.check("--ios", "yuki", "--android", "malik", "--apk-path", "app.apk",
                            "--ios-app-path", "Demo.app")
        self.assertIn("--apk-path", output)
        self.assertIn("--ios-app-path", output)

    def test_no_platform_or_non_codex_model_cannot_start_a_local_run(self):
        output = self.check("--ios", "none", "--android", "", model="sonnet")
        self.assertIn("at least one", output)
        self.assertIn("codex:<model-id>", output)
        self.assertIn("codex:<model-id>", self.check("--android", "malik", model="codex"))

    def test_invalid_command_lines_do_not_echo_private_arguments(self):
        typo = self.check("--ios", "yuki", "--ios-buid", "build --token=SECRET")
        self.assertNotIn("SECRET", typo)
        self.assertIn("--help", typo)
        invalid = self.check("--ios", "yuki,token=SECRET")
        self.assertNotIn("SECRET", invalid)
        self.assertIn("--ios", invalid)

    def test_missing_project_still_reports_platform_toolchains_and_compile_sdk(self):
        self.compile_sdk.unlink()
        for name in ("java", "javac", "xcodebuild"):
            (self.bin / name).unlink()
        output = self.check("--android", "malik", "--ios", "yuki", "--app-dir", "absent")
        for detail in ("--app-dir", "java", "javac", "xcodebuild", "SDK Platform"):
            self.assertIn(detail, output)

    def test_exact_api_also_accepts_a_standard_arm64_play_store_image(self):
        play = self.image.parents[2] / "google_apis_playstore/arm64-v8a/system.img"
        play.parent.mkdir(parents=True)
        self.image.rename(play)
        self.check("--android", "malik", success=True)

    def test_malformed_plist_cannot_hide_other_diagnostics(self):
        app = self.home / "Demo.app"
        app.mkdir()
        (app / "Info.plist").write_text("<plist><dict><key>date</key><date>bad</date></dict></plist>")
        output = self.check("--ios", "yuki", "--ios-app-path", "Demo.app", "--android", "anna")
        self.assertIn("android-30", output)
        self.assertIn("--ios-app-path", output)

    def test_installed_maui_workload_does_not_supply_a_missing_project_target(self):
        (self.home / "Demo.csproj").write_text(
            "<UseMaui>true</UseMaui><TargetFramework>net10.0-android</TargetFramework>")
        self.tool("dotnet", "workload list", "maui 10.0.0")
        output = self.check("--app-dir", str(self.home), "--ios", "yuki")
        self.assertIn("-ios", output)
        self.assertIn(".csproj", output)
