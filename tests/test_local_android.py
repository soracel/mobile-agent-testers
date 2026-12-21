"""Offline local runs against a prebuilt APK through the launcher, MCP and summary."""
import json
import os
from pathlib import Path
import signal
import shutil
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_mobile import LocalRun, executable  # noqa: E402


class AndroidFixture(LocalRun):
    platform = "android"
    persona = "grace"

    def setUp(self):
        super().setUp()
        self.screens(2, (1080, 1920), (540, 960))
        self.env.update(ANDROID_HOME=str(self.work / "sdk"), ANDROID_SERIAL="unrelated-phone")
        image = self.work / "sdk/system-images/android-34/google_apis/arm64-v8a/system.img"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"system")
        self.apk = self.work / "private app.apk"
        self.package("arm64-v8a")
        for name in ("gradle", "sdkmanager", "adb", "emulator"):
            executable(self.bin / name, '#!/bin/sh\necho "$0 $*" >> "$HOME/unexpected"\nexit 1\n')
        executable(self.bin / "avdmanager", """#!/bin/sh
if [ "$*" = 'list device -c' ]; then echo pixel_7; echo pixel_4; exit; fi
echo "$*" >> "$HOME/unexpected"
exit 1
""")
        self.command = [sys.executable, "scripts/local.py", "run", "--android", self.persona,
                        "--model", "codex:gpt-6.2-sol"]

    def package(self, abi):
        with zipfile.ZipFile(self.apk, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"manifest")
            archive.writestr(f"lib/{abi}/libexample.so", b"library")

    def prepare_emulator(self, foreground="com.example.shop", activity="com.example.shop/.Welcome"):
        executable(self.bin / "aapt2", """#!/bin/sh
test "$1 $2" = "dump badging" && test -s "$3" || exit 1
echo "package: name='com.example.shop' versionName='1.0'
minSdkVersion:'30'"
""")
        executable(self.bin / "avdmanager", """#!/bin/sh
if [ "$*" = 'list device -c' ]; then echo pixel_7; echo pixel_4; exit; fi
echo "$ANDROID_AVD_HOME" > "$HOME/avds"
echo "$*" >> "$HOME/create"
test "$1 $2" = 'create avd' || exit 1
while [ "$1" != --name ]; do shift || exit 1; done
echo "$2" > "$ANDROID_AVD_HOME/name"
echo target=android-34 > "$ANDROID_AVD_HOME/$2.ini"
""")
        executable(self.bin / "emulator", f"#!{sys.executable}\n" + """
import os, signal, socket, sys
from pathlib import Path
avd = Path(os.environ['ANDROID_AVD_HOME'])
assert sys.argv[sys.argv.index('-avd') + 1] == (avd / 'name').read_text().strip()
port = sys.argv[sys.argv.index('-report-console') + 1].split(':')[1].split(',')[0]
def shutdown(*args):
    if (Path.home() / "interrupt-shutdown").exists():
        import time
        os.kill(os.getppid(), signal.SIGINT)
        time.sleep(1)
        (Path.home() / "shut-down").touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, shutdown)
pid = Path.home() / 'emulator.pid'
if pid.exists():
    try:
        os.kill(int(pid.read_text()), 0)
    except ProcessLookupError:
        pass
    else:
        sys.exit("Two emulators running at once")
pid.write_text(str(os.getpid()))
signal.alarm(45)
print('private emulator output', flush=True)
with socket.create_connection(('127.0.0.1', int(port))) as client:
    client.sendall(b'5578')
signal.pause()
""")
        executable(self.bin / "adb", """#!/bin/sh
if [ "$1" = '-s' ]; then ANDROID_SERIAL=$2; shift 2; fi
echo "$ANDROID_SERIAL $*" >> "$HOME/device.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION|CODEX_HOME' >> "$HOME/leaks"
echo 'private device diagnostic' >&2
case "$*" in
  'emu avd name') cat "$(cat "$HOME/avds")/name"; echo OK ;;
  'shell getprop sys.boot_completed') echo 1 ;;
  'shell id -u') echo 0 ;;
  'shell cat /system/etc/hosts') echo '127.0.0.1 localhost' ;;
  'push '*) cp "$2" "$HOME/hosts" ;;
  'shell ping -c 1 -W 1 analytics.example') echo 'PING analytics.example (127.0.0.1) 56 bytes' ;;
  'shell ping6 -c 1 -W 1 analytics.example') echo 'PING analytics.example(::1) 56 bytes' ;;
  'shell ping -c 1 -W 1 private.example') echo 'PING private.example (127.0.0.1) 56 bytes' ;;
  'shell ping6 -c 1 -W 1 private.example') echo 'PING private.example(2001:db8::5) 56 bytes' ;;
  'shell getprop ro.build.version.sdk')
    if grep -q android-30 "$HOME/create"; then echo 30; else echo 34; fi ;;
  'shell getprop ro.product.cpu.abi') echo arm64-v8a ;;
  'shell getprop persist.sys.locale') cat "$HOME/locale" 2>/dev/null || echo en-US ;;
  'shell setprop persist.sys.locale ja-JP') echo ja-JP > "$HOME/locale" ;;
  'shell monkey '*)
    # Android 10 on the Nexus 5X refuses Monkey's default system-key events.
    echo '** SYS_KEYS has no physical keys but with factor 2.0%.' >&2
    exit 251 ;;
  'shell cmd package resolve-activity '*)
    echo 'priority=0 preferredOrder=0 match=0x108000 specificIndex=-1 isDefault=false'
    echo 'RESOLVED_ACTIVITY' ;;
  'shell am start '*)
    case " $* " in
      *' -W '*' -n com.example.shop/.Welcome '*) echo 'Status: ok'; touch "$HOME/launched" ;;
      *) echo 'Error: Activity not started, unable to resolve Intent' >&2 ;;
    esac ;;
  'shell dumpsys window')
    test -f "$HOME/launched" || exit 1
    echo 'mCurrentFocus=Window{abc u0 FOREGROUND/.Main}' ;;
  'exec-out screencap -p')
    n=$(grep -c screencap "$HOME/device.log")
    echo "$n" > "$HOME/count"
    cat "$HOME/screen-$n.png" ;;
  'exec-out cat '*) echo '<?xml version="1.0"?><hierarchy><node text="private Search" bounds="[700,1400][900,1600]"/></hierarchy>' ;;
esac
""".replace("FOREGROUND", foreground).replace("RESOLVED_ACTIVITY", activity))


class LocalAndroid(AndroidFixture):
    def setUp(self):
        super().setUp()
        self.command.extend(["--apk-path", self.apk.name])

    def test_wrong_abi_stops_before_creating_an_emulator(self):
        self.package("x86_64")
        output = self.launch(status=1)
        self.assertIn("arm64-compatible Android APK", output)
        self.assertFalse((self.work / "sessions").exists())

    def test_two_personas_reuse_one_prebuilt_apk_on_fresh_emulators(self):
        self.prepare_emulator()
        self.screens(4, (1080, 1920), (540, 960))
        self.calls.append(("tap", {"x": 800, "y": 1500}))
        self.answer["screens"] = ["02"]
        self.env.update(CODEX_MAX_ACTIONS="1", CODEX_TIMEOUT_MINUTES="7")
        # Simulate a developer replacing the source APK after the first install.
        adb = self.bin / "adb"
        adb.rename(self.bin / "device-adb")
        executable(adb, """#!/bin/sh
if [ "$3" = install ]; then
    cp "$5" "$HOME/installed-$(wc -l < "$HOME/create" | tr -d ' ')"
    echo replacement > "$HOME/private app.apk"
fi
exec device-adb "$@"
""")
        original = self.apk.read_bytes()
        output = self.launch("--android", "malik", "--block-hosts", "analytics.example")
        self.assertIn("grace: finished", output)
        self.assertIn("malik: finished", output)
        self.assertEqual((self.work / "installed-1").read_bytes(), original)
        self.assertEqual((self.work / "installed-2").read_bytes(), original)
        self.assertEqual(self.apk.read_text(), "replacement\n")
        created = (self.work / "create").read_text().splitlines()
        self.assertEqual(len({line.split("--name ")[1].split()[0] for line in created}), 2)
        commands = (self.work / "device.log").read_text()
        self.assertEqual(commands.count("shell ping6 "), 2)
        self.assertIn("font_scale 2.0", commands)
        self.assertIn("font_scale 1.0", commands)
        run, = (self.work / "runs").iterdir()
        self.assertIn("2 complete, 0 incomplete", (run / "SUMMARY.md").read_text())
        for pid in ("grace", "malik"):
            results = run / pid / "results"
            self.assertTrue((results / pid / "trace.json").is_file())
            self.assertTrue((results / pid / "02.png").is_file())
            self.assertIn("private emulator output", (results / "device.log").read_text())

    def test_bundled_model_missing_from_chatgpt_stops_before_boot_without_fallback(self):
        self.prepare_emulator()
        self.command[self.command.index("codex:gpt-6.2-sol")] = "codex:gpt-5.5"
        output = self.launch(status=1)
        self.assertIn("codex debug models", output)
        self.assertFalse((self.work / "create").exists())
        self.assertFalse((self.work / "sessions").exists())

    def test_incomplete_first_persona_run_does_not_hide_the_next_result(self):
        self.prepare_emulator()
        (self.work / "screen-1.png").write_bytes(b"broken capture")
        output = self.launch("--android", "malik")
        self.assertIn("WARNING: grace: incomplete", output)
        self.assertIn("malik: finished", output)
        run, = (self.work / "runs").iterdir()
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("1 complete, 1 incomplete. 1 completed with no issues.", summary)
        self.assertIn("grace: incomplete", summary)
        self.assertIn("malik: finished", summary)

    def test_provider_rejection_before_first_screen_identifies_unavailable_model(self):
        self.prepare_emulator()
        self.provider_error = dict(status=400, code=None, before_screen=True,
                                   message="The 'private' model is not supported with a ChatGPT account.")
        output = self.launch()
        self.assertIn("incomplete (model unavailable) (0 actions)", output)
        run, = (self.work / "runs").iterdir()
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("incomplete (model unavailable) (0 actions)", summary)
        self.assertNotIn("private", summary)
        self.assertNotIn("screencap", (self.work / "device.log").read_text())
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-6.2-sol"])

    def test_resolved_activity_must_belong_to_the_installed_apk_before_launch(self):
        self.prepare_emulator(activity="com.example.shop.other/.Welcome")
        self.assertIn("launcher activity", self.launch(status=1))
        self.assertNotIn("am start", (self.work / "device.log").read_text())
        self.assertFalse((self.work / "sessions").exists())

    def test_unexpected_foreground_app_stops_before_the_mission(self):
        self.prepare_emulator("com.example.shop.other")
        output = self.launch(status=1)
        self.assertIn("foreground", output)
        self.assertFalse((self.work / "sessions").exists())
        created = (self.work / "create").read_text()
        self.assertIn("--device pixel_7", created)
        self.assertIn("--package system-images;android-34;google_apis;arm64-v8a", created)
        log = (self.work / "device.log").read_text()
        self.assertIn("settings put system font_scale 2.0", log)
        self.assertIn("settings put secure high_text_contrast_enabled 1", log)
        self.assertIn("emu geo fix -87.6298 41.8781", log)
        self.assertIn("install ", log)
        self.assertIn("android.intent.category.LAUNCHER -p com.example.shop", log)
        self.assertIn("-n com.example.shop/.Welcome", log)
        self.assertTrue(all(line.startswith("emulator-5578 ") for line in log.splitlines()))
        self.assertEqual((self.work / "leaks").read_text(), "")
        self.assertFalse(Path((self.work / "avds").read_text().strip()).exists())

    def test_prebuilt_apk_uses_saved_chatgpt_sign_in_and_keeps_private_replayable_evidence(self):
        self.prepare_emulator()
        self.env.update(CODEX_MAX_ACTIONS="1", CODEX_TIMEOUT_MINUTES="7",
                        SUMMARY_WEBHOOK_URL="https://example.invalid/", SUMMARY_GROUPING="1")
        self.calls.append(("tap", {"x": 800, "y": 1500}))
        self.answer["screens"] = ["02"]
        self.probes = {0: [["shell", {}]]}
        output = self.launch()
        self.assertIn("host blocking is off", output)
        self.assertIn("grace: finished", output)
        self.assert_restricted_session()
        run, = (self.work / "runs").iterdir()
        self.assertEqual(run.stat().st_mode & 0o077, 0)
        self.assertIn("1 complete, 0 incomplete", (run / "SUMMARY.md").read_text())
        results = run / "grace/results"
        self.assertIn("private CLI diagnostic", (results / "agent-errors.txt").read_text())
        self.assertIn("private emulator output", (results / "device.log").read_text())
        folder = results / "grace"
        self.assertIn("private report", (folder / "report.md").read_text())
        for name in ("01.png", "02.xml", "actions.tsv", "findings.json"):
            self.assertTrue((folder / name).stat().st_size)
        trace = json.loads((folder / "trace.json").read_text())
        self.assertEqual(trace["provenance"]["model"], "gpt-6.2-sol")
        self.assertEqual(trace["steps"][1]["action"]["kind"], "tapOn")
        log = (self.work / "device.log").read_text()
        self.assertIn("emulator-5578 shell input tap 800 1500", log)
        self.assertTrue(all(line.startswith("emulator-5578 ") for line in log.splitlines()))
        self.assertEqual((self.work / "leaks").read_text(), "")
        self.assertFalse(Path((self.work / "avds").read_text().strip()).exists())

    def test_an_unverified_second_host_block_stops_before_launch(self):
        self.prepare_emulator()
        output = self.launch("--block-hosts", "analytics.example private.example", status=1)
        self.assertIn("block", output)
        commands = (self.work / "device.log").read_text()
        self.assertIn("analytics.example", commands)
        self.assertIn("private.example", commands)
        self.assertNotIn("am start", commands)
        self.assertNotIn("monkey", commands)
        self.assertFalse((self.work / "sessions").exists())
        hosts = (self.work / "hosts").read_text()
        self.assertIn("127.0.0.1 analytics.example", hosts)
        self.assertIn("::1 private.example", hosts)
        self.assertFalse(Path((self.work / "avds").read_text().strip()).exists())

    def test_verified_blocks_and_non_default_settings_reach_an_incomplete_persona_run(self):
        self.prepare_emulator()
        image = self.work / "sdk/system-images/android-30/google_apis/arm64-v8a/system.img"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"system")
        self.command[self.command.index("grace")] = "kenji"
        self.answer["report"] = ""
        output = self.launch("--block-hosts", "analytics.example")
        self.assertIn("WARNING: kenji: incomplete", output)
        run, = (self.work / "runs").iterdir()
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("0 complete, 1 incomplete", summary)
        self.assertNotIn("1 completed with no issues", summary)
        self.assertTrue((run / "kenji/results/kenji/01.png").is_file())
        log = (self.work / "device.log").read_text()
        self.assertLess(log.index("ping6"), log.index("am start"))
        for command in ("setprop persist.sys.locale ja-JP", "cmd uimode night yes",
                        "emu network speed edge", "emu network delay 500:3000"):
            self.assertIn(command, log)

    def test_termination_during_the_mission_reaps_owned_processes_but_keeps_evidence(self):
        self.prepare_emulator()
        other = self.work / ".android/avd/other.ini"
        other.parent.mkdir(parents=True)
        other.write_text("unrelated emulator")
        self.cli = {"interrupt_after_screen": True}
        try:
            self.launch(status=143)
            for path in self.work.glob("*.pid"):
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(path.read_text()), 0)
        finally:
            for path in self.work.glob("*.pid"):
                try:
                    os.kill(int(path.read_text()), signal.SIGTERM)
                except ProcessLookupError:
                    pass
        self.assertEqual(other.read_text(), "unrelated emulator")
        self.assertTrue(self.apk.is_file())
        self.assertFalse(Path((self.work / "avds").read_text().strip()).parent.exists())
        run, = (self.work / "runs").iterdir()
        self.assertTrue((run / "grace/results/grace/01.png").is_file())
        self.assertTrue((run / "grace/results/agent-events.jsonl").is_file())

    def test_invalid_persona_settings_cannot_reach_the_device_shell(self):
        self.prepare_emulator()
        path = self.work / "personas.json"
        personas = json.loads(path.read_text())
        grace = next(p for p in personas if p["id"] == self.persona)
        grace["locale"] = "en-US; private command"
        path.write_text(json.dumps(personas))
        output = self.launch(status=1)
        self.assertIn("personas.json", output)
        self.assertFalse((self.work / "create").exists())

    def test_reused_emulator_serial_cannot_receive_mission_actions(self):
        self.prepare_emulator()
        self.calls.append(("tap", {"x": 800, "y": 1500}))
        self.cli = {"replace_after_screen": True}
        output = self.launch()
        self.assertIn("incomplete", output)
        log = (self.work / "device.log").read_text()
        self.assertIn("exec-out screencap", log)
        self.assertNotIn("shell input tap", log)

    def test_wrong_cli_version_stops_before_provisioning(self):
        self.prepare_emulator()
        executable(self.bin / "codex", """#!/bin/sh
case "$*" in
  "login status") echo 'Logged in using ChatGPT' ;;
  --version) echo 'codex-cli 0.177.2' ;;
  *) echo "$*" >> "$HOME/unexpected"; exit 1 ;;
esac
""")
        self.assertIn("0.177.1", self.launch(status=1))
        self.assertFalse((self.work / "create").exists())

    def test_missing_serial_guard_cannot_fall_back_to_adb_on_path(self):
        self.prepare_emulator()
        (self.work / "scripts/android/shim/adb").chmod(0o600)
        output = self.launch(status=1)
        self.assertIn("shim", output)
        self.assertFalse((self.work / "sessions").exists())
        self.assertFalse((self.work / "create").exists())

    def test_ambiguous_or_incomplete_personas_stop_before_provisioning(self):
        self.prepare_emulator()
        path = self.work / "personas.json"
        grace = next(p for p in json.loads(path.read_text()) if p["id"] == "grace")
        for records in ([grace, grace], [dict(grace, goal="")], [dict(grace, profile=None)]):
            with self.subTest(records=len(records)):
                path.write_text(json.dumps(records))
                self.assertIn("personas.json", self.launch(status=1))
                self.assertFalse((self.work / "create").exists())

    def test_interruption_during_shutdown_waits_for_the_emulator(self):
        self.prepare_emulator("other.app")
        (self.work / "interrupt-shutdown").touch()
        self.launch(status=130)
        self.assertTrue((self.work / "shut-down").exists())
        self.assertFalse(Path((self.work / "avds").read_text().strip()).exists())

    def test_rejected_typing_stays_in_raw_notes_without_becoming_a_replay_step(self):
        self.prepare_emulator()
        self.calls.append(("type", {"text": "private value"}))
        self.cli = {"replace_after_screen": True}
        self.assertIn("incomplete", self.launch())
        run, = (self.work / "runs").iterdir()
        folder = run / "grace/results/grace"
        self.assertTrue((folder / "actions.tsv").is_file())
        self.assertFalse((folder / "trace.json").exists())
        self.assertNotIn("shell input text", (self.work / "device.log").read_text())

    def test_checkout_path_cannot_redirect_device_commands_to_a_fallback_adb(self):
        self.prepare_emulator()
        checkout = self.work / "project:android"
        checkout.mkdir()
        shutil.copytree(self.work / "scripts", checkout / "scripts")
        for name in ("personas.json", "AGENT_BRIEF.md"):
            shutil.copyfile(self.work / name, checkout / name)
        self.command[1] = str(checkout / "scripts/local.py")
        self.assertIn("shim", self.launch(status=1))
        self.assertFalse((self.work / "create").exists())
