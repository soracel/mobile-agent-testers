"""Offline persona runs through the local launcher with a prebuilt Simulator app."""
import json
import os
from pathlib import Path
import plistlib
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from codex_mobile import LocalRun, executable  # noqa: E402
from test_local import runtime  # noqa: E402

MODEL = "iPhone SE (3rd generation)"
UDID = "AF9C1012-23C4-4321-AAAF-121212121212"
DEVICE = """#!/bin/sh
echo "$(basename "$0") $*" >> "$HOME/device.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION|CODEX_HOME' >> "$HOME/leaks"
echo 'private device diagnostic' >&2
case "$*" in
  "simctl list -j runtimes") cat "$HOME/runtimes" ;;
  "vtool -arch arm64 -show-build "*/Shop) test -x "$5" && echo " platform IOSSIMULATOR
 minos 18.4.1" ;;
  "simctl create "*)
    echo "$3" > "$HOME/name"
    mkdir -p "$HOME/Library/Developer/CoreSimulator/Devices/ASSIGNED_UDID/data/Library/Preferences"
    echo "ASSIGNED_UDID" ;;
  "simctl list -j devices "*) echo '{"devices":{}}' ;;
  "simctl list -j devices")
    printf '{"devices":{"com.apple.CoreSimulator.SimRuntime.iOS-18-4-1":[
      {"name":"existing","udid":"CCCCCCCC-1111-2222-3333-DDDDDDDDDDDD"},
      {"name":"%s","udid":"ASSIGNED_UDID","deviceTypeIdentifier":"id.iPhone SE (3rd generation)",
       "dataPath":"%s/Library/Developer/CoreSimulator/Devices/ASSIGNED_UDID/data","state":"Shutdown"}
    ]}}' "$(cat "$HOME/name")" "$HOME" ;;
  "simctl boot ASSIGNED_UDID "*)
    cp -R "$HOME/Library/Developer/CoreSimulator/Devices/ASSIGNED_UDID/data/Library/Preferences" "$HOME/at-boot" ;;
  "simctl install ASSIGNED_UDID "*)
    test -x "$4/Shop" || exit 1
    echo "$4" > "$HOME/installed" ;;
  "simctl launch ASSIGNED_UDID com.example.shop") echo "com.example.shop: 421" ;;
  "simctl io ASSIGNED_UDID screenshot "*)
    n=$(grep -c ' screenshot ' "$HOME/device.log")
    echo "$n" > "$HOME/count"
    cp "$HOME/screen-$n.png" "$6" ;;
  "simctl spawn ASSIGNED_UDID launchctl list") echo "421 0 UIKitApplication:com.example.shop[123]" ;;
  "describe-ui --udid ASSIGNED_UDID")
    echo '[{"type":"Application","pid":421,"frame":{"width":375,"height":667},"AXLabel":"private Shop"}]' ;;
  "simctl delete ASSIGNED_UDID") touch "$HOME/deleted" ;;
  "simctl "*" ASSIGNED_UDID"*|"tap "*" --udid ASSIGNED_UDID") ;;
  *) echo "$*" >> "$HOME/unexpected"; exit 1 ;;
esac
""".replace("ASSIGNED_UDID", UDID)


def simulator_tools(folder):
    for name in ("xcrun", "axe"):
        executable(folder / name, DEVICE)


def simulator_bundle(app):
    app.mkdir()
    executable(app / "Shop", "prebuilt simulator executable")
    info = dict(CFBundleIdentifier="com.example.shop", CFBundleExecutable="Shop",
                CFBundleSupportedPlatforms=["iPhoneSimulator"])
    (app / "Info.plist").write_bytes(plistlib.dumps(info))
    return info


class LocalIOS(LocalRun):
    platform = "ios"
    persona = "sven"

    def setUp(self):
        super().setUp()
        # Keep the stand-in runtime and Sven's device in sync even with a local override.
        path = self.work / "personas.json"
        personas = json.loads(path.read_text())
        sven = next(p for p in personas if p["id"] == self.persona)
        sven["device"].update(simulator=MODEL, ios=18)
        path.write_text(json.dumps(personas))
        self.screens(2, (750, 1334), (375, 667))
        self.env.update(UDID="unrelated")
        self.app = self.work / "private Shop.app"
        self.info = simulator_bundle(self.app)
        for name in ("pod", "xcodebuild", "sudo", "pfctl", "defaults", "dscacheutil"):
            executable(self.bin / name, '#!/bin/sh\necho "$0 $*" >> "$HOME/unexpected"\nexit 1\n')
        self.runtimes = [runtime("18.4.1", MODEL), runtime("26.0", MODEL),
                         runtime("18.5", MODEL) | {"supportedArchitectures": ["x86_64"]}]
        simulator_tools(self.bin)
        self.command = [sys.executable, "scripts/local.py", "run", "--ios", self.persona,
                        "--model", "codex:gpt-6.2-sol", "--ios-app-path", self.app.name]

    def launch(self, *args, status=0):
        (self.app / "Info.plist").write_bytes(plistlib.dumps(self.info))
        (self.work / "runtimes").write_text(json.dumps({"runtimes": self.runtimes}))
        output = super().launch(*args, status=status)
        self.assertEqual((self.work / "leaks").read_text(), "")
        self.commands = (self.work / "device.log").read_text().splitlines()
        if (self.work / "name").exists():
            self.assertTrue((self.work / "deleted").exists(), self.commands)
        if (self.work / "installed").exists():
            self.assertFalse(Path((self.work / "installed").read_text().strip()).exists())
        self.assertTrue((self.app / "Shop").exists())
        return output

    def test_missing_exact_runtime_does_not_substitute_another_model_major_or_architecture(self):
        self.runtimes[0] = runtime("18.4.1", "iPhone 16")
        output = self.launch(status=1)
        self.assertIn(f"iOS 18 runtime supporting {MODEL}", output)
        self.assertNotIn("--android", output)
        self.assertFalse((self.work / "sessions").exists())

    def test_invalid_persona_cannot_reach_the_simulator_or_create_result_paths(self):
        path = self.work / "personas.json"
        sven = next(p for p in json.loads(path.read_text()) if p["id"] == self.persona)
        for change in (dict(device=None), dict(locale="sv-SE;private"), dict(geo=[59, 200]),
                       dict(device=dict(sven["device"], text_size="giant")), dict(goal="")):
            with self.subTest(field=list(change)):
                path.write_text(json.dumps([dict(sven, **change)]))
                self.assertIn("personas.json", self.launch(status=1))
                self.assertFalse((self.work / "runs").exists())

    def test_invalid_bundle_identifier_stops_before_provisioning(self):
        self.info["CFBundleIdentifier"] = "-private"
        self.assertIn("arm64 iOS Simulator .app", self.launch(status=1))
        self.assertFalse((self.work / "runs").exists())

    def test_cyclic_bundle_link_is_rejected_without_printing_its_path(self):
        (self.app / "private-cycle").symlink_to("private-cycle")
        self.assertIn("link", self.launch(status=1))
        self.assertFalse((self.work / "runs").exists())

    def test_prebuilt_app_runs_with_saved_chatgpt_login_and_private_point_sized_evidence(self):
        self.env.update(CODEX_MAX_ACTIONS="1", CODEX_TIMEOUT_MINUTES="7",
                        SUMMARY_WEBHOOK_URL="https://example.invalid", SUMMARY_GROUPING="1")
        (self.work / "scripts/android/shim/adb").unlink()
        reports = self.work / "Library/Logs/DiagnosticReports"
        reports.mkdir(parents=True)
        (reports / "unrelated-mac-app.ips").write_text("other crash")
        self.calls.append(("tap", {"x": 250, "y": 520}))
        self.probes = {0: [["shell", {}]]}
        self.answer["screens"] = ["02"]
        output = self.launch()
        self.assertIn("host blocking is off", output)
        self.assertIn("sven: finished", output)
        name = (self.work / "name").read_text().strip()
        self.assertIn(f"xcrun simctl create {name} id.{MODEL} com.apple.CoreSimulator.SimRuntime.iOS-18-4-1",
                      self.commands)
        for option in (f"boot {UDID} --arch=arm64", f"ui {UDID} appearance dark",
                       f"ui {UDID} content_size accessibility-extra-extra-extra-large",
                       f"ui {UDID} increase_contrast enabled", f"location {UDID} set 59.3293,18.0686",
                       f"launch {UDID} com.example.shop", f"shutdown {UDID}", f"delete {UDID}"):
            self.assertIn("xcrun simctl " + option, self.commands)
        prefs = self.work / "at-boot"
        settings = plistlib.loads((prefs / ".GlobalPreferences.plist").read_bytes())
        self.assertEqual(settings["AppleLanguages"], ["sv-SE"])
        self.assertEqual(settings["AppleLocale"], "sv_SE")
        self.assertEqual(settings["AppleKeyboards"], ["en_US@sw=QWERTY;hw=US"])
        motion = f"xcrun simctl spawn {UDID} defaults write com.apple.Accessibility ReduceMotionEnabled -bool true"
        self.assertLess(self.commands.index(f"xcrun simctl ui {UDID} increase_contrast enabled"),
                        self.commands.index(motion))
        self.assertLess(self.commands.index(motion), self.commands.index(f"xcrun simctl launch {UDID} com.example.shop"))
        self.assertIn(f"axe tap -x 250 -y 520 --udid {UDID}", self.commands)
        requests = self.assert_restricted_session()
        prompt = requests[0]["input"][0]["content"][0]["text"]
        for detail in ("sv-SE", "iOS 18.4.1", "com.example.shop", "points"):
            self.assertIn(detail, prompt)
        run, = (self.work / "runs").iterdir()
        self.assertEqual(run.stat().st_mode & 0o077, 0)
        self.assertIn("1 complete, 0 incomplete", (run / "SUMMARY.md").read_text())
        results = run / "sven/results"
        self.assertIn("private device diagnostic", (results / "device.log").read_text())
        self.assertIn("private report", (results / "sven/report.md").read_text())
        self.assertEqual(json.loads((results / "sven/findings.json").read_text()), self.answer["findings"])
        image = (results / "sven/02.png").read_bytes()
        self.assertEqual(struct.unpack(">II", image[16:24]), (375, 667))
        self.assertFalse(list(run.rglob("*.ips")))
        self.assertNotIn("unrelated-mac-app", str(requests))

    def simulate_boot(self, seconds, readiness=0):
        # Advance only the launcher's clock while simctl is busy.
        with (self.work / "sitecustomize.py").open("a") as hooks:
            hooks.write(f"""
import subprocess, time
run_command = subprocess.run
clock = time.monotonic
elapsed = 0
def slow_boot(command, *args, **kwargs):
    global elapsed
    if command[:2] == ["xcrun", "simctl"]:
        duration = {{"boot": {seconds}, "bootstatus": {readiness}}}.get(command[2], 0)
        timeout = kwargs.get("timeout")
        if timeout is not None and timeout < duration:
            raise subprocess.TimeoutExpired(command, timeout, output=b"private boot diagnostic")
        elapsed += duration
    return run_command(command, *args, **kwargs)
time.monotonic = lambda: clock() + elapsed
subprocess.run = slow_boot
""")

    def test_cold_simulator_boot_can_take_longer_than_thirty_seconds(self):
        self.simulate_boot(45)
        self.assertIn("sven: finished", self.launch())
        self.assertIn(f"xcrun simctl bootstatus {UDID}", self.commands)

    def test_simulator_boot_timeout_keeps_diagnostics_and_deletes_the_device(self):
        self.simulate_boot(310)
        self.assertIn("Simulator startup timed out", self.launch(status=1))
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)
        self.assertFalse((self.work / "sessions").exists())
        run, = (self.work / "runs").iterdir()
        log = (run / "sven/results/device.log").read_text()
        self.assertIn("simctl boot timed out", log)
        self.assertIn("private boot diagnostic", log)
        self.assertIn("sven: incomplete", (run / "SUMMARY.md").read_text())

    def test_simulator_boot_and_readiness_share_one_startup_budget(self):
        self.simulate_boot(45, readiness=270)
        self.assertIn("Simulator startup timed out", self.launch(status=1))
        self.assertFalse((self.work / "installed").exists())

    def test_simulator_boot_error_is_reported_even_when_already_shut_down(self):
        executable(self.bin / "xcrun", DEVICE.replace('case "$*" in', f'''case "$*" in
  "simctl boot {UDID} "*) echo "launchd failed to respond" >&2; exit 60 ;;
  "simctl shutdown {UDID}") echo "Already shut down" >&2; exit 149 ;;'''))
        output = self.launch(status=1)
        self.assertIn("simctl boot failed (exit 60)", output)
        self.assertNotIn("launchd", output)
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)
        self.assertFalse((self.work / "sessions").exists())
        run, = (self.work / "runs").iterdir()
        self.assertIn("launchd failed to respond", (run / "sven/results/device.log").read_text())

    def slow_foreground_checks(self):
        # Charge each AXe probe 15 seconds on the launcher's clock only.
        with (self.work / "sitecustomize.py").open("a") as hooks:
            hooks.write("""
import subprocess, sys, time  # Keep subprocess timeouts on the real clock.
if sys.argv[0].endswith("local.py"):
    clock = time.monotonic
    log = Path.home() / "device.log"
    def elapsed():
        probes = log.read_text().count("axe describe-ui ") if log.exists() else 0
        return clock() + 15 * probes
    time.monotonic = elapsed
""")

    def test_cold_launch_waits_for_the_app_to_replace_the_initial_foreground(self):
        self.slow_foreground_checks()
        describe = f'"describe-ui --udid {UDID}")'
        executable(self.bin / "axe", DEVICE.replace(describe, describe + """
    if [ ! -f "$HOME/started" ]; then
      touch "$HOME/started"
      echo '[{"type":"Application","pid":77}]'
      exit 0
    fi"""))
        self.assertIn("sven: finished", self.launch())
        self.assertTrue((self.work / "started").exists())
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-6.2-sol"])

    def test_running_app_in_background_cannot_start_a_mission(self):
        self.slow_foreground_checks()
        executable(self.bin / "axe", DEVICE.replace('"pid":421', '"pid":4210'))
        self.assertIn("different foreground process", self.launch(status=1))
        self.assertIn(f"axe describe-ui --udid {UDID}", self.commands)
        self.assertFalse((self.work / "sessions").exists())
        self.assertFalse((self.work / "requests.jsonl").exists())

    def host_resolver(self):
        executable(self.bin / "dscacheutil", """#!/bin/sh
echo "dscacheutil $*" >> "$HOME/device.log"
test "$1 $2 $3 $4" = "-q host -a name" || exit 1
case "$5" in
  analytics.example|private.example)
    echo "name: $5"
    echo "ipv6_address: ::1"
    echo "name: $5"
    echo "ip_address: 127.0.0.1"
    if [ "$5" = private.example ]; then echo 'ipv6_address: 2001:db8::1'; fi ;;
esac
""")

    def test_each_requested_host_must_be_blocked_before_launch(self):
        self.host_resolver()
        output = self.launch("--block-hosts", "analytics.example private.example", status=1)
        self.assertIn("block", output)
        for host in ("analytics.example", "private.example"):
            self.assertIn("dscacheutil -q host -a name " + host, self.commands)
        self.assertFalse(any("simctl launch " in line for line in self.commands))
        self.assertFalse((self.work / "sessions").exists())

    def test_verified_blocks_allow_an_incomplete_run_to_keep_partial_evidence(self):
        self.host_resolver()
        self.answer["report"] = ""
        output = self.launch("--block-hosts", "analytics.example")
        self.assertIn("WARNING: sven: incomplete", output)
        self.assertLess(self.commands.index("dscacheutil -q host -a name analytics.example"),
                        self.commands.index(f"xcrun simctl launch {UDID} com.example.shop"))
        run, = (self.work / "runs").iterdir()
        summary = (run / "SUMMARY.md").read_text()
        self.assertIn("0 complete, 1 incomplete", summary)
        self.assertNotIn("1 completed with no issues", summary)
        self.assertTrue((run / "sven/results/sven/01.png").is_file())
        self.assertFalse((run / "sven/results/sven/report.md").exists())

    def test_interrupt_while_creating_still_removes_the_new_simulator(self):
        executable(self.bin / "xcrun", DEVICE.replace('echo "$3" > "$HOME/name"',
                                                     'echo "$3" > "$HOME/name"; kill -INT "$PPID"'))
        self.launch(status=130)
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)
        self.assertFalse((self.work / "sessions").exists())

    def test_stale_create_output_never_targets_an_existing_simulator(self):
        old = "CCCCCCCC-1111-2222-3333-DDDDDDDDDDDD"
        executable(self.bin / "xcrun", DEVICE.replace(f'echo "{UDID}"', f'echo "{old}"'))
        self.assertIn("identifier", self.launch(status=1))
        self.assertFalse(any(old in line for line in self.commands))
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)
        self.assertFalse((self.work / "sessions").exists())

    def test_interrupt_during_deletion_finishes_cleanup_and_keeps_evidence(self):
        executable(self.bin / "xcrun", DEVICE.replace('touch "$HOME/deleted"',
                                                     'kill -INT "$PPID"; /bin/sleep 1; touch "$HOME/deleted"'))
        self.launch(status=130)
        run, = (self.work / "runs").iterdir()
        self.assertTrue((run / "sven/results/sven/01.png").is_file())
        self.assertTrue((run / "sven/results/agent-output.json").is_file())

    def test_termination_during_the_mission_keeps_the_last_capture(self):
        self.cli = {"interrupt_after_screen": True}
        self.launch(status=143)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.work / "cli.pid").read_text()), 0)
        run, = (self.work / "runs").iterdir()
        self.assertTrue((run / "sven/results/sven/01.png").is_file())
        self.assertTrue((run / "sven/results/agent-events.jsonl").is_file())

    def test_empty_build_or_api_credentials_never_provision_or_start_a_session(self):
        self.assertIn("Supply a command", self.launch("--ios-build", " ", status=1))
        self.env["OPENAI_API_KEY"] = "private-key"
        self.assertIn("OPENAI_API_KEY", self.launch(status=1))
        self.assertFalse((self.work / "name").exists())
        self.assertFalse((self.work / "sessions").exists())

    def test_empty_lookup_is_not_proof_of_a_host_block(self):
        self.host_resolver()
        self.assertIn("block", self.launch("--block-hosts", "missing.example", status=1))
        self.assertFalse(any("simctl launch " in line for line in self.commands))
        self.assertFalse((self.work / "sessions").exists())

    def test_unexpected_created_model_is_disposed_before_boot(self):
        executable(self.bin / "xcrun", DEVICE.replace("id." + MODEL, "id.iPhone 16"))
        self.launch(status=1)
        self.assertFalse(any("simctl boot " in line for line in self.commands))
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)

    def test_temporary_inventory_failure_does_not_orphan_the_new_device(self):
        before_list = '"simctl list -j devices")'
        executable(self.bin / "xcrun", DEVICE.replace(before_list, before_list + """
    if [ ! -e "$HOME/retry" ]; then touch "$HOME/retry"; exit 1; fi"""))
        self.host_resolver()
        self.assertIn("block", self.launch("--block-hosts", "missing.example", status=1))
        self.assertIn(f"xcrun simctl delete {UDID}", self.commands)

    def test_ctrl_c_during_removal_of_the_app_copy_finishes_cleanup(self):
        # Send a real signal at the filesystem boundary, after deleting the device.
        with (self.work / "sitecustomize.py").open("a") as hooks:
            hooks.write("""
import os, signal, sys
def interrupt_removal(event, args):
    if event == "shutil.rmtree" and (Path.home() / "deleted").exists():
        if Path(args[0]) == Path((Path.home() / "installed").read_text().strip()).parent:
            os.kill(os.getpid(), signal.SIGINT)
sys.addaudithook(interrupt_removal)
""")
        self.host_resolver()
        self.assertIn("interrupted", self.launch("--block-hosts", "missing.example", status=130))

    def test_bundle_or_executable_requiring_a_newer_ios_stops_before_creation(self):
        for minimum in ("plist", "executable"):
            with self.subTest(minimum=minimum):
                if minimum == "plist":
                    self.info["MinimumOSVersion"] = "26.0"
                else:
                    self.info["MinimumOSVersion"] = "18.0"
                    executable(self.bin / "xcrun", DEVICE.replace("minos 18.4.1", "minos 18.4.2"))
                self.assertIn("iOS", self.launch(status=1))
                self.assertFalse((self.work / "name").exists())

    def test_redirected_simulator_preferences_cannot_change_mac_preferences(self):
        host = self.work / "Library/Preferences"
        host.mkdir(parents=True)
        original = plistlib.dumps({"AppleLocale": "de_CH"})
        (host / ".GlobalPreferences.plist").write_bytes(original)
        guest = self.work / "Library/Developer/CoreSimulator/Devices" / UDID / "data/Library"
        guest.mkdir(parents=True)
        (guest / "Preferences").symlink_to(host)
        self.assertIn("preferences", self.launch(status=1))
        self.assertEqual((host / ".GlobalPreferences.plist").read_bytes(), original)
        self.assertFalse(any("simctl boot " in line for line in self.commands))
