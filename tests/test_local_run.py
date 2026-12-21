"""Offline local runs from a trusted project through both device tools and the summary."""
import json
import os
from pathlib import Path
import shutil
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_mobile import executable  # noqa: E402
from test_local import runtime  # noqa: E402
from test_local_android import AndroidFixture  # noqa: E402
from test_local_ios import DEVICE, MODEL, UDID, simulator_bundle, simulator_tools  # noqa: E402


class LocalBuilds(AndroidFixture):
    def setUp(self):
        super().setUp()
        self.prepare_emulator()
        simulator_tools(self.bin)
        (self.work / "runtimes").write_text(json.dumps({"runtimes": [runtime("18.4.1", MODEL)]}))
        self.project = self.work / "private project"
        self.project.mkdir()
        (self.project / "source").write_text("uncommitted")
        shutil.copyfile(self.apk, self.project / "fixture.apk")
        self.command.extend(["--app-dir", self.project.name])

    def test_a_failed_build_keeps_private_diagnostics_and_never_uses_its_output(self):
        output = self.launch("--android-build",
                             'pwd > "$HOME/copy"; cp fixture.apk built.apk; echo private-failure >&2; exit 7',
                             "--apk-path", "built.apk", status=1)
        self.assertIn("build failed", output)
        run, = (self.work / "runs").iterdir()
        self.assertIn("private-failure", (run / "build-android.log").read_text())
        self.assertFalse((self.project / "built.apk").exists())
        self.assertFalse(Path((self.work / "copy").read_text().strip()).exists())
        self.assertFalse((self.work / "create").exists())

    def test_local_run_prevents_only_idle_sleep_and_releases_on_failure(self):
        executable(self.bin / "caffeinate", """#!/bin/sh
test "$*" = "-i -w $PPID" || exit 1
echo "$$" > "$HOME/awake"
exec /bin/sleep 10
""")
        output = self.launch("--android-build", "/bin/sleep 1; exit 1", "--apk-path", "demo.apk", status=1)
        self.assertIn("build failed", output)
        self.assertTrue((self.work / "awake").exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.work / "awake").read_text()), 0)

    def test_duplicate_persona_and_missing_runtime_are_reported_before_either_build(self):
        output = self.launch("--android", "grace", "--ios", "yuki",
                             "--android-build", 'touch "$HOME/unexpected"', "--apk-path", "demo.apk",
                             "--ios-build", 'touch "$HOME/unexpected"', "--ios-app-path", "Shop.app", status=1)
        self.assertIn("once", output)
        self.assertIn("iOS 18 runtime", output)
        self.assertFalse((self.work / "runs").exists())

    def test_missing_or_unsuitable_ios_build_stops_before_the_prebuilt_android_run(self):
        for command in ("true", "mkdir Shop.app"):
            with self.subTest(command=command):
                output = self.launch("--apk-path", self.apk.name, "--ios", "clara",
                                     "--ios-build", command, "--ios-app-path", "Shop.app", status=1)
                self.assertIn("--ios-app-path", output)
                self.assertFalse((self.work / "create").exists())
                self.assertFalse((self.work / "name").exists())

    def test_custom_build_must_produce_its_own_apk_even_if_an_old_one_exists(self):
        old = self.project / "old.apk"
        shutil.copyfile(self.apk, old)
        output = self.launch("--android-build", "true", "--apk-path", old.name, status=1)
        self.assertIn("--apk-path", output)
        self.assertEqual(old.read_bytes(), self.apk.read_bytes())
        self.assertFalse((self.work / "create").exists())

    def test_apk_minimum_sdk_must_support_the_oldest_selected_device_before_building_ios(self):
        image = self.work / "sdk/system-images/android-30/google_apis/arm64-v8a/system.img"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"system")
        for field in ("minSdkVersion", "sdkVersion"):
            with self.subTest(field=field):
                executable(self.bin / "aapt2", f"""#!/bin/sh
echo "package: name='com.example.shop' versionName='1.0'
{field}:'33'"
""")
                output = self.launch("--apk-path", self.apk.name, "--android", "kenji", "--ios", "clara",
                                     "--ios-build", 'touch "$HOME/started"', "--ios-app-path", "Shop.app", status=1)
                self.assertIn("--apk-path", output)
                self.assertIn("API 30", output)
                self.assertFalse((self.work / "started").exists())
                self.assertFalse((self.work / "create").exists())

    def test_snapshot_links_cannot_redirect_dependency_changes_to_the_checkout(self):
        source = self.project / "source"
        (self.project / "linked").symlink_to(source)
        output = self.launch("--android-build", "echo changed > linked; exit 1",
                             "--apk-path", "demo.apk", status=1)
        self.assertEqual(source.read_text(), "uncommitted")
        self.assertIn("link", output)

    def test_relative_link_cannot_cross_between_platform_copies(self):
        project = self.project.rename(self.work / "android")
        (project / "linked").symlink_to("../android/source")
        output = self.launch("--app-dir", project, "--android-build", 'touch "$HOME/started"; cp fixture.apk new.apk',
                             "--apk-path", "new.apk", "--ios", "clara",
                             "--ios-build", "cat linked; exit 1", "--ios-app-path", "Demo.app", status=1)
        self.assertIn("link", output)
        self.assertFalse((self.work / "started").exists())

    def test_interrupted_custom_build_stops_its_children_and_removes_only_its_copy(self):
        command = """
pwd > "$HOME/copy"
( /bin/sleep 1; touch "$HOME/orphan" ) &
kill -TERM "$PPID"
wait
"""
        self.launch("--android-build", command, "--apk-path", "demo.apk", status=143)
        time.sleep(1.2)
        self.assertFalse((self.work / "orphan").exists())
        self.assertFalse(Path((self.work / "copy").read_text().strip()).exists())
        self.assertEqual((self.project / "source").read_text(), "uncommitted")
        self.assertFalse((self.work / "create").exists())

    def test_interrupted_second_device_keeps_a_summary_and_the_first_personas_evidence(self):
        app = self.project / "Fixture.app"
        simulator_bundle(app)
        executable(self.bin / "xcrun", DEVICE.replace('echo "$3" > "$HOME/name"',
                                                     'echo "$3" > "$HOME/name"; kill -INT "$PPID"'))
        output = self.launch("--android-build", "cp fixture.apk new.apk", "--apk-path", "new.apk",
                             "--ios", "clara", "--ios-app-path", app, status=130)
        self.assertIn("interrupted", output)
        self.assertTrue((self.work / "deleted").exists())
        self.assertTrue((app / "Shop").exists())
        run, = (self.work / "runs").iterdir()
        self.assertTrue((run / "grace/results/grace/01.png").exists())
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("1 complete, 1 incomplete. 1 completed with no issues.", summary)
        self.assertIn("clara: incomplete", summary)
        self.assertIn("grace: finished", summary)

    def test_mixed_builds_share_uncommitted_source_and_keep_changes_in_separate_copies(self):
        for platform in ("android", "ios"):
            self.screens(2, (750, 1334), (375, 667), platform=platform)
        simulator_bundle(self.project / "Fixture.app")
        executable(self.project / "build", """#!/bin/bash
set -eu
test -z "${ANTHROPIC_API_KEY-}${CODEX_HOME-}${UDID-}${ANDROID_SERIAL-}"
test "$(cat source)" = uncommitted
test ! -e generated
pwd >> "$HOME/builds"
echo private build diagnostic >&2
echo dependency-change > source
mkdir generated
if [ "$1" = android ]; then
    # Simulate the developer editing the checkout while the first build runs.
    echo newer > "$HOME/private project/source"
    cp fixture.apk "generated/Shop app.apk"
else
    cp -R Fixture.app "generated/Shop app.app"
fi
""")
        output = self.launch("--android", "malik", "--ios", "clara",
                             "--android-build", "./build android", "--apk-path", "generated/Shop app.apk",
                             "--ios-build", "./build ios", "--ios-app-path", "generated/Shop app.app")
        builds = (self.work / "builds").read_text().splitlines()
        self.assertEqual(len(builds), 2)
        self.assertEqual(len(set(builds)), 2)
        self.assertFalse(any(Path(folder).exists() for folder in builds))
        self.assertFalse((self.project / "generated").exists())
        self.assertEqual((self.project / "source").read_text(), "newer\n")
        run, = (self.work / "runs").iterdir()
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("3 complete, 0 incomplete", summary)
        for name in ("grace", "malik", "clara"):
            self.assertIn(f"{name}: finished", output)
            self.assertIn(f"{name}: finished", summary)
            results = run / name / "results"
            self.assertTrue((results / name / "report.md").is_file())
            self.assertTrue((results / name / "01.png").is_file())
        self.assertIn(f"simctl delete {UDID}", (self.work / "device.log").read_text())
