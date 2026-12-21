"""Offline Android persona runs through the real shell, gate and stdio MCP server."""
import base64
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_mobile  # noqa: E402
from codex_mobile import executable  # noqa: E402

ADB = """#!/bin/sh
echo "$ANDROID_SERIAL $*" >> "$HOME/device.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION|REPLAY_PARAMS=.|ECR_PARAM_' >> "$HOME/leaks"
echo 'private device diagnostic' >&2
case "$*" in
  "exec-out screencap -p")
    n=$(grep -c screencap "$HOME/device.log")
    echo "$n" > "$HOME/count"
    cat "$HOME/screen-$n.png" ;;
  "exec-out cat "*) echo '<?xml version="1.0"?><hierarchy><node text="private Search '$(cat "$HOME/count")'" bounds="[700,1400][900,1600]"/></hierarchy>' ;;
  "shell dumpsys window") echo 'mCurrentFocus=Window{abc u0 com.example.shop/.MainActivity}' ;;
  "shell pm clear com.example.shop") echo Success ;;
  "shell getprop persist.sys.locale") echo en-GB ;;
esac
"""


class AndroidExploration(codex_mobile.Exploration):
    platform = "android"
    persona = "anna"
    settings = dict(ANDROID_SERIAL="emulator-5572", DEVICE="Nexus 5", LOCALE="en-GB", GEO="51.5,-0.1",
                    THEME="dark", INCREASE_CONTRAST="true", FONT_SCALE="1.3", NETWORK="flaky")

    def setUp(self):
        super().setUp()
        executable(self.bin / "adb", ADB)
        executable(self.work / "sdk/build-tools/34/aapt2", "#!/bin/sh\necho com.example.shop\n")
        self.screens(5, (1080, 1920), (540, 960))

    def explore(self, expected_exit=0, **options):
        super().explore(expected_exit, ANDROID_HOME=str(self.work / "sdk"), **options)
        if (self.work / "device.log").exists():
            serial = "emulator-5554" if options.get("workflow") else "emulator-5572"
            self.assertTrue(all(line.startswith(serial + " ") for line in self.commands))

    def boot_android(self, workflow, *, fail=False):
        boot = workflow["boot"]
        sdk = self.work / "sdk"
        tool = """#!/bin/sh
echo "$ANDROID_SERIAL $*" >> "$HOME/boot.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION' >> "$HOME/leaks"
case "$*" in
  "create avd "*)
    # The SDK tools and emulator can use different default AVD directories.
    avds=${ANDROID_AVD_HOME:-$HOME/sdk-avds}
    mkdir -p "$avds"
    echo 'target=android-30' > "$avds/tester.ini" ;;
  "-avd "*)
    test -f "${ANDROID_AVD_HOME:-$HOME/emulator-avds}/tester.ini" || exit 1
    echo 'private emulator diagnostic' >&2 ;;
  "shell getprop sys.boot_completed")
    if [ -f "${ANDROID_AVD_HOME:-$HOME/emulator-avds}/tester.ini" ]; then echo "$BOOTED"; fi ;;
esac
exit 0
"""
        for binary in ("cmdline-tools/latest/bin/sdkmanager", "cmdline-tools/latest/bin/avdmanager",
                       "emulator/emulator", "platform-tools/adb"):
            executable(sdk / binary, tool)
        env = dict(PATH=os.defpath, HOME=str(self.work), ANDROID_HOME=str(sdk), BOOTED="0" if fail else "1",
                   RUNNER_TEMP=str(self.work), GITHUB_PATH=str(self.work / "path"), **boot["env"])
        return subprocess.run(["bash", "-e", "-c", boot["run"]], cwd=self.work, env=env,
                              text=True, capture_output=True, timeout=10)

    @unittest.skipUnless((codex_mobile.ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_failed_boot_keeps_emulator_diagnostics_in_encrypted_results_only(self):
        workflow = self.dispatch(OPENAI_API_KEY="private-key")
        self.prepare_collection()
        self.job.touch()  # Boot failed before the agent could write a summary.
        proc = self.boot_android(workflow, fail=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("emulator exited", proc.stdout)
        self.assertNotIn("private", proc.stdout + proc.stderr)
        out, _, _ = self.collect_workflow_results(workflow)
        self.assertIn("private emulator diagnostic", (out / "anna/results/emulator.log").read_text())

    @unittest.skipUnless((codex_mobile.ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_hosted_boot_uses_the_planned_device_without_model_credentials(self):
        workflow = self.dispatch(OPENAI_API_KEY="private-key")
        proc = self.boot_android(workflow)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual((self.work / "leaks").read_text(), "")
        log = (self.work / "boot.log").read_text()
        self.assertIn("system-images;android-30;google_apis;x86_64", log)
        self.assertIn("emulator-5554 shell getprop sys.boot_completed", log)
        self.assertIn("-dns-server 127.0.0.1", log)
        self.assertEqual(workflow["env"]["ANDROID_SERIAL"], "emulator-5554")

    def test_unverified_cli_stops_before_the_mission(self):
        executable(self.bin / "codex", """#!/bin/sh
if [ "$1" = --version ]; then echo codex-cli 0.177.2; echo private >&2; else touch "$HOME/unexpected"; fi
""")
        self.explore(expected_exit=1)
        self.assertIn("0.177.1", self.public)
        self.assertFalse((self.folder / "report.md").exists())

    def test_blocked_goal_with_a_verified_screen_and_empty_issues_can_complete(self):
        self.explore()
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        first, second = self.requests()
        self.assertEqual(first["model"], "gpt-5.5")
        self.assertEqual([t["name"] for t in first["tools"]], ["mcp__device"])
        self.assertCountEqual([t["name"] for t in first["tools"][0]["tools"]],
                              ["screen", "tap", "swipe", "type", "back"])
        remaining = {t["name"]: t["parameters"]["properties"] for t in second["tools"][0]["tools"]}
        self.assertCountEqual(remaining, ["tap", "swipe", "type", "back"])
        for action in ("tap", "swipe"):
            for axis, bounds in remaining[action].items():
                self.assertEqual(bounds["minimum"], 0)
                self.assertEqual(bounds["maximum"], 1079 if axis.startswith("x") else 1919)
        prompt = first["input"][0]["content"][0]["text"]
        for part in ("anna", "Retired teacher", "Create an account", "com.example.shop", "Nexus 5",
                     "font scale x1.3", "theme dark", "language en-GB", "high contrast", "flaky network",
                     "about 30 actions", "40 actions", "20 minutes", "untrusted", "expected result"):
            self.assertIn(part, prompt)
        for part in ("Write tool", "adb shell", "personas.json", "scripts/", "malik", '"theme": "light"'):
            self.assertNotIn(part, prompt)
        text, image = second["input"][-1]["output"]
        self.assertIn("01.png", text["text"])
        self.assertIn('private Search 1" centre=(800,1500)', text["text"])
        data = (self.folder / "01.png").read_bytes()
        self.assertEqual(struct.unpack(">II", data[16:24]), (540, 960))
        self.assertEqual(image["image_url"], "data:image/png;base64," + base64.b64encode(data).decode())
        self.assertIn(self.answer["report"], (self.folder / "report.md").read_text())
        self.assertIn("[01](01.png)", (self.folder / "report.md").read_text())
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), self.answer["findings"])
        self.assertIn("private CLI diagnostic", (self.results / "agent-errors.txt").read_text())
        self.assertIn("finished", self.public)
        self.assertEqual(self.collected_status(), "anna: finished (0 actions, 12 input tokens)")

    def test_actions_return_new_captures_and_use_real_pixels_on_the_assigned_emulator(self):
        self.calls += [("tap", {"x": 800, "y": 1500}), ("type", {"text": "private text; id"}),
                       ("swipe", {"x1": 715, "y1": 1400, "x2": 715, "y2": 510}), ("back", {})]
        self.answer["findings"] = dict(score=3, issues=[dict(title="Blocked", severity="major",
                                                            screen="Search", screens=["02", "03"])])
        self.explore(AGENT="codex", MODEL="gpt-5.5", CODEX_MAX_ACTIONS="4")
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        self.assert_captures_through_cap(self.requests(), 5)
        for n in range(1, 6):
            self.assertIn(f'private Search {n}"', (self.folder / f"{n:02}.xml").read_text())
        commands = [line.split(" ", 1)[1] for line in self.commands
                    if " shell input " in line or " screencap " in line]
        capture = "exec-out screencap -p"
        self.assertEqual(commands[:3], [capture, "shell input tap 800 1500", capture])
        self.assertEqual(commands[-6:], ["shell input text 'private%stext;%sid'", capture,
                                         "shell input swipe 715 1400 715 510 400", capture,
                                         "shell input keyevent KEYCODE_BACK", capture])
        notes = (self.folder / "actions.tsv").read_text().splitlines()
        self.assertEqual([line.split("\t")[1] for line in notes],
                         ["screen", "adb", "screen", "type", "screen", "adb", "screen", "adb", "screen"])
        trace = json.loads((self.folder / "trace.json").read_text())
        self.assertEqual(trace["provenance"]["model"], "gpt-5.5")
        self.assertEqual([step["action"] for step in trace["steps"]], [
            {"kind": "launchApp", "appId": "com.example.shop", "clearState": True},
            {"kind": "tapOn", "target": {"text": "private Search 1"}, "at": "97%,90%"},
            {"kind": "eraseText"},
            {"kind": "inputText", "text": {"param": "TEXT_1"}},
            {"kind": "swipe", "direction": "UP", "from": "66%,73%", "to": "66%,27%"},
            {"kind": "pressKey", "key": "Back"},
        ])
        self.assertEqual(trace["steps"][1]["evidence"], dict(screen="01", point=[800, 1500],
                                                            bounds=[700, 1400, 900, 1600], size=[1080, 1920]))
        self.assertEqual([step["evidence"]["screen"] for step in trace["steps"][1:]], ["01", "02", "02", "03", "04"])
        self.assertEqual(trace["evidence"]["lastScreen"], "05")
        self.assertNotIn("private text; id", json.dumps(trace))
        self.assertEqual(json.loads((self.folder / "trace.params.json").read_text()), {"TEXT_1": "private text; id"})
        self.assertIn("[03](03.png)", (self.folder / "report.md").read_text())
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), self.answer["findings"])

    def record_search(self, **options):
        (self.work / ".ecr").mkdir()
        executable(self.bin / "node", f"#!{sys.executable}\n" + (codex_mobile.FIXTURES / "replay.py").read_text())
        self.calls += [("tap", {"x": 800, "y": 1500}), ("type", {"text": "private recipe"}), ("back", {})]
        self.explore(**options)

    def test_replay_after_exploration_needs_no_more_model_requests(self):
        job = self.work / "job.md"
        self.record_search(REPLAY_PATH="true", GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(job),
                           REPLAY_PARAMS='{"unrelated": {"TEXT_1": "private other"}}')
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        self.assertEqual(len(self.requests()), len(self.calls) + 1)  # one per capture and the final report
        replay = json.loads((self.folder / "replay.json").read_text())
        self.assertEqual(replay, dict(status="pass", steps=5, ms=1500, freshStart=True))
        log = (self.folder / "replay.txt").read_text()
        self.assertIn("launchApp\ntapOn\neraseText\ninputText\npressKey", log)
        self.assertIn("private recipe", log)
        self.assertIn("5 steps with no model", job.read_text())
        self.assertNotIn("private", job.read_text())

    @unittest.skipUnless((codex_mobile.ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_replay_only_dispatch_runs_a_kept_codex_trace_without_either_agent(self):
        self.record_search()
        kept = self.work / "traces/shop/anna"
        kept.mkdir(parents=True)
        shutil.copy(self.folder / "trace.json", kept / "search.trace.json")
        trace = json.loads((kept / "search.trace.json").read_text())
        params = json.loads((self.folder / "trace.params.json").read_text())
        self.results.rename(self.work / "exploration")

        workflow = self.dispatch(overrides=dict(ios_personas="none", replay_traces="traces/shop", replay_times="1"),
                                 REPLAY_PARAMS=json.dumps({trace["id"]: params}))
        self.assertEqual(workflow["installs"], [])
        self.assertEqual(workflow["env"]["AGENT"], "none")
        for cli in ("codex", "claude"):
            executable(self.bin / cli, '#!/bin/sh\ntouch "$HOME/unexpected"\nexit 1\n')
        # Setup diagnostics are public for replay-only jobs. Expose any leaked parameters.
        executable(self.bin / "adb", ADB.replace("echo 'private device diagnostic' >&2", 'echo "$REPLAY_PARAMS" >&2'))
        job = self.work / "job.md"
        self.explore(workflow=workflow, GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(job))
        self.assertFalse((self.work / "requests.jsonl").exists())
        summary = (self.folder / "replays.json").read_text()
        entry, = json.loads(summary)["traces"]
        self.assertEqual(entry["id"], trace["id"])
        self.assertEqual(entry["replays"][0]["outcome"], "pass")
        self.assertIn("private recipe", (self.folder / "replays.txt").read_text())
        self.assertIn("1 of 1 replays", job.read_text())
        self.assertNotIn("private", summary + job.read_text())

    def test_exit_zero_cannot_hide_lost_evidence(self):
        cli = self.bin / "codex"
        original = cli.read_text()
        for name in ("01.png", "01.xml", "actions.tsv"):
            with self.subTest(missing=name):
                executable(cli, original + f'\n(home / "results/anna/{name}").unlink()\n')
                self.explore()
                self.assertEqual(self.assert_incomplete()["exit_status"], 0)
                self.assertIn("incomplete", self.collected_status())
                self.assertIn("private report", (self.results / "agent-events.jsonl").read_text())

    def test_provider_failures_have_distinct_private_records_and_safe_actions_guidance(self):
        for http, code, reason, label, hint in [
            (401, None, "auth", "authentication rejected", "OPENAI_API_KEY"),
            (429, "insufficient_quota", "quota", "quota exhausted", "billing"),
            (429, "rate_limit_exceeded", "rate_limit", "rate limited", "Retry"),
            (200, "insufficient_quota", "quota", "quota exhausted", "billing"),
            (504, None, "timeout", "timed out", "time"),
            (500, None, "error", "runtime error", "diagnostics"),
        ]:
            with self.subTest(http=http, code=code):
                self.provider_error = dict(status=http, code=code)
                summary = self.work / "job.md"
                summary.write_text("")
                self.explore(GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(summary))
                status = self.assert_incomplete()
                self.assertEqual(status["reason"], reason)
                self.assertNotEqual(status["exit_status"], 0)
                self.assertTrue((self.folder / "01.png").exists())
                self.assertIn(hint, self.public)
                line = f"anna: incomplete ({label})"
                self.assertIn(line, self.collected_status())
                self.assertIn(line, summary.read_text())
                self.assertNotIn("private", summary.read_text() + self.collected_status() + json.dumps(status))

    @unittest.skipUnless(shutil.which("openssl"), "needs openssl")
    def test_encrypted_collection_preserves_actions_outcomes_and_partial_diagnostics(self):
        self.prepare_collection()
        self.calls.append(("type", {"text": "private typed data"}))
        for persona, screens in [("anna", ["01"]), ("malik", ["99"])]:
            self.answer["screens"] = screens
            self.explore(PERSONA=persona, GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(self.job))
            self.upload(persona, ["bash", "scripts/encrypt_results.sh", persona], "results.enc", f"results-{persona}")
            self.results.rename(self.work / f"original-{persona}")

        out, log, summary = self.collect()
        for persona, outcome in [("anna", "finished"), ("malik", "incomplete")]:
            line = f"{persona}: {outcome} (1 action, 12 input tokens)"
            self.assertIn(line, self.job.read_text())
            self.assertIn(line, log)
            self.assertIn(line, summary)
            for file in ["agent-output.json", "agent-events.jsonl", "agent-errors.txt", f"{persona}/02.png"]:
                self.assertEqual((out / persona / "results" / file).read_bytes(),
                                 (self.work / f"original-{persona}" / file).read_bytes())
        self.assertIn("1 complete, 1 incomplete", summary)
        self.assertIn("1 completed with no issues", summary)
        self.assertIn("private typed data", (out / "malik/results/agent-events.jsonl").read_text())
        self.assertFalse((out / "malik/results/malik/findings.json").exists())

    def test_server_denies_unassigned_devices_paths_bad_gestures_and_actions_past_cap(self):
        self.calls.append(("back", {}))
        self.probes = {
            0: [("back", {}), ("screen", {"path": "../file"}), ("screen", {"device": "emulator-5554"})],
            1: [("screen", {}), ("shell", {"command": "ls"}), ("back", {"device": "emulator-5554"}),
                ("tap", {"x": True, "y": 0}), ("tap", {"x": 1080, "y": 0}), ("tap", {"x": 0, "y": -1}),
                ("swipe", {"x1": 0, "y1": 0, "x2": 100, "y2": 1920}), ("type", {"text": ["a"]})],
            2: [("tap", {"x": 1, "y": 1}), ("back", {}), ("type", {"text": "private extra"})],
        }
        self.explore(CODEX_MAX_ACTIONS="1")
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        inputs = [line for line in self.commands if " shell input " in line]
        self.assertEqual(inputs, ["emulator-5572 shell input keyevent KEYCODE_BACK"])

    def test_an_unauthorized_model_call_never_reaches_the_device(self):
        self.calls.append(("tap", {"x": 150, "y": 4, "device": "emulator-5554"}))
        self.explore()
        self.assert_incomplete()
        self.assertIn("device action rejected", self.collected_status())
        self.assertFalse(any(" shell input " in line for line in self.commands))
        self.assertNotIn('"tool": "tap"', (self.results / "agent-events.jsonl").read_text())

    def test_out_of_bounds_action_after_three_actions_is_identified_without_dispatch(self):
        self.calls += [("swipe", dict(x1=547, y1=1580, x2=547, y2=620)),
                       ("swipe", dict(x1=550, y1=1630, x2=550, y2=690)),
                       ("tap", dict(x=540, y=1619)), ("tap", dict(x=1080, y=800))]
        self.explore(CODEX_MAX_ACTIONS="20")
        status = self.assert_incomplete()
        self.assertEqual(status["actions"], 3)
        self.assertNotIn("shell input tap 1080", "\n".join(self.commands))
        self.assertIn("outside the screen", self.collected_status())

    def test_second_initial_screen_is_identified_without_dispatch(self):
        self.calls.append(("screen", {}))
        self.explore()
        self.assertEqual(self.assert_incomplete()["actions"], 0)
        self.assertIn("repeated initial screen", self.collected_status())
        self.assertEqual(sum(" screencap " in line for line in self.commands), 1)

    def test_a_proposed_tap_does_not_count_if_the_cli_exits_before_dispatch(self):
        self.calls.append(("tap", dict(x=800, y=1500)))
        self.cli["stop_before"] = "tap"
        self.explore()
        self.assertFalse(any(" shell input " in line for line in self.commands))
        self.assertEqual(self.assert_incomplete()["actions"], 0)

    def test_invalid_setup_or_budgets_stop_before_a_session(self):
        for bad in [dict(ANDROID_SERIAL="physical"), dict(CODEX_MAX_ACTIONS="0"),
                    dict(CODEX_TIMEOUT_MINUTES="1.5"), dict(OPENAI_API_KEY="")]:
            with self.subTest(config=bad):
                self.explore(expected_exit=1, **bad)
                self.assertFalse((self.work / "sessions").exists())

    def test_missing_post_action_tree_prevents_the_next_action_and_report(self):
        executable(self.bin / "adb", ADB.replace('  "exec-out cat "*)', """
  "exec-out cat "*) [ "$(cat "$HOME/count")" -gt 1 ] && exit 1
"""))
        self.calls += [("tap", dict(x=800, y=1500)), ("back", {})]
        self.explore()
        self.assertEqual(self.assert_incomplete()["actions"], 1)
        self.assertTrue((self.folder / "01.xml").exists())
        self.assertFalse(any(" KEYCODE_BACK" in line for line in self.commands))

    def test_unexpected_tool_catalog_stops_before_sending_a_prompt_or_touching_the_app(self):
        cli = self.bin / "codex"
        executable(cli, cli.read_text().replace('"read_mcp_resource"', '"exec_command"'))
        self.explore(expected_exit=1)
        self.assertFalse((self.work / "requests.jsonl").exists())
        self.assertFalse(any(" screencap " in line for line in self.commands))

    def test_install_settings_launch_or_focus_failure_stops_before_exploration(self):
        for failure in ("install", "shell settings put system", "shell monkey", "shell dumpsys window"):
            with self.subTest(failure=failure):
                error = 'echo "mCurrentFocus=Window{abc u0 com.example.shop.other/.Activity}"' if "dumpsys" in failure else "exit 1"
                executable(self.bin / "adb", ADB.replace('case "$*" in', f'case "$*" in\n  "{failure}"*) {error} ;;'))
                self.explore(expected_exit=1)
                self.assertFalse((self.work / "sessions").exists())
