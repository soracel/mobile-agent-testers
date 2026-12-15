"""Offline Android persona runs through the real shell, gate and stdio MCP server."""
import base64
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_mobile  # noqa: E402
from codex_mobile import executable  # noqa: E402

ADB = """#!/bin/sh
echo "$ANDROID_SERIAL $*" >> "$HOME/device.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION' >> "$HOME/leaks"
echo 'private device diagnostic' >&2
case "$*" in
  "exec-out screencap -p")
    n=$(grep -c screencap "$HOME/device.log")
    echo "$n" > "$HOME/count"
    cat "$HOME/screen-$n.png" ;;
  "exec-out cat "*) echo '<?xml version="1.0"?><hierarchy><node text="private Search '$(cat "$HOME/count")'" bounds="[700,1400][900,1600]"/></hierarchy>' ;;
  "shell dumpsys window") echo 'mCurrentFocus=Window{abc u0 com.example.shop/.MainActivity}' ;;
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
            self.assertTrue(all(line.startswith("emulator-5572 ") for line in self.commands))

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
        first, second = [json.loads(line) for line in (self.work / "requests.jsonl").read_text().splitlines()]
        self.assertEqual(first["model"], "gpt-5.5")
        self.assertEqual([t["name"] for t in first["tools"]], ["mcp__device"])
        self.assertCountEqual([t["name"] for t in first["tools"][0]["tools"]],
                              ["screen", "tap", "swipe", "type", "back"])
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
        self.assertIn("complete", self.public)
        self.assertEqual(self.collected_status(), "anna: finished (0 actions)")

    def test_actions_return_new_captures_and_use_real_pixels_on_the_assigned_emulator(self):
        self.calls += [("tap", {"x": 800, "y": 1500}), ("type", {"text": "private text; id"}),
                       ("swipe", {"x1": 715, "y1": 1400, "x2": 715, "y2": 510}), ("back", {})]
        self.answer["findings"] = dict(score=3, issues=[dict(title="Blocked", severity="major",
                                                            screen="Search", screens=["02", "03"])])
        self.explore(AGENT="codex", MODEL="gpt-5.5", CODEX_MAX_ACTIONS="4")
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        requests = [json.loads(line) for line in (self.work / "requests.jsonl").read_text().splitlines()]
        self.assertEqual(len(requests), 6)
        self.assertEqual(requests[-1]["tools"], [])
        images = set()
        for n, req in enumerate(requests[1:], 1):
            text, image = req["input"][-1]["output"]
            self.assertIn(f"{n:02}.png", text["text"])
            self.assertIn(f'private Search {n}"', text["text"])
            self.assertIn(f'private Search {n}"', (self.folder / f"{n:02}.xml").read_text())
            images.add(image["image_url"])
            self.assertEqual(base64.b64decode(image["image_url"].split(",")[1]),
                             (self.folder / f"{n:02}.png").read_bytes())
        self.assertEqual(len(images), 5)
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
        self.assertIn("[03](03.png)", (self.folder / "report.md").read_text())
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), self.answer["findings"])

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
        self.assertFalse(any(" shell input " in line for line in self.commands))
        self.assertNotIn('"tool": "tap"', (self.results / "agent-events.jsonl").read_text())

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
        self.assert_incomplete()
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
