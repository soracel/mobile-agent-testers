"""Offline iOS persona runs through the real shell, gate and stdio MCP server."""
import base64
import json
from pathlib import Path
import plistlib
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_mobile  # noqa: E402
from codex_mobile import executable  # noqa: E402

UDID = "AF9C1012-23C4-4321-AAAF-121212121212"
DEVICE = """#!/bin/sh
echo "$(basename "$0") $*" >> "$HOME/device.log"
env | grep -E 'KEY|TOKEN|MOBILE_SESSION' >> "$HOME/leaks"
echo 'private device diagnostic' >&2
case "$*" in
  "simctl io "*" screenshot "*)
    n=$(grep ' screenshot ' "$HOME/device.log" | grep -vc '/00-raw.png')
    if [ "$n" = 0 ]; then n=1; fi
    echo "$n" > "$HOME/count"
    cp "$HOME/screen-$n.png" "$6" ;;
  "describe-ui "*)
    n=$(cat "$HOME/count")
    cat "$HOME/tree-$n.json" ;;
  "simctl spawn "*" launchctl list") echo "UIKitApplication:com.example.shop[123]" ;;
  "simctl pbcopy "*) cat > "$HOME/paste" ;;
esac
"""


class IOSExploration(codex_mobile.Exploration):
    platform = "ios"
    persona = "sven"
    settings = dict(UDID=UDID, DEVICE="iPhone SE (3rd generation), iOS 18.4", LOCALE="sv-SE", GEO="59.3,18.0",
                    TEXT_SIZE="accessibility-extra-extra-extra-large", THEME="dark", COLOR_FILTER="deuteranopia",
                    INCREASE_CONTRAST="true", REDUCE_MOTION="true")

    def setUp(self):
        super().setUp()
        for name in ("xcrun", "axe"):
            executable(self.bin / name, DEVICE)
        app = self.work / "app/Shop.app"
        app.mkdir(parents=True)
        (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.shop"}))
        self.screens(8, (750, 1334), (375, 667))
        for n in range(1, 9):
            button = dict(type="Button", AXLabel=f"private Search {n}", frame=dict(x=220, y=500, width=60, height=40))
            self.tree(n, [dict(type="Application", frame=dict(x=0, y=0, width=375, height=667), children=[button])])

    def tree(self, number, nodes):
        (self.work / f"tree-{number}.json").write_text(json.dumps(nodes))

    def collect_failed_startup(self, error):
        workflow = self.dispatch(OPENAI_API_KEY="private-key")
        self.prepare_collection()
        self.job.touch()  # Setup failures precede the Codex job summary.
        executable(self.bin / "axe", f'#!/bin/sh\necho "{error}" >&2\nexit 1\n')
        self.explore(expected_exit=1, workflow=workflow, GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(self.job))
        self.assertFalse((self.work / "requests.jsonl").exists())
        self.assertFalse((self.work / "sessions").exists())
        out, _, _ = self.collect_workflow_results(workflow)
        saved = out / "sven/results"
        self.assertIn(error, (saved / "device.log").read_text())
        self.assertFalse((saved / "sven/01.png").exists())
        self.assertFalse((saved / "agent-output.json").exists())
        return saved

    @unittest.skipUnless((codex_mobile.ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_unavailable_initial_screen_stops_before_model_and_keeps_diagnostics_private(self):
        self.collect_failed_startup("private AXe capture failed")
        self.assertFalse(any("kickstart" in cmd for cmd in self.commands))

    def test_slow_screen_startup_retries_before_the_single_paid_session(self):
        executable(self.bin / "axe", DEVICE.replace('case "$*" in', '''
if [ ! -f "$HOME/ready" ]; then
    touch "$HOME/ready"
    echo "private AXe starting up" >&2
    exit 1
fi
case "$*" in'''))
        self.explore()
        self.assertIn("private AXe starting up", (self.results / "device.log").read_text())
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        self.assertIn("sven: finished (0 actions,", self.collected_status())
        self.assertFalse(list(self.work.glob("ios-screen.*")))

    def test_translation_failure_recovers_only_the_assigned_simulator_before_codex(self):
        restart = f"xcrun simctl spawn {UDID} launchctl kickstart -k user/foreground/com.apple.CoreSimulator.bridge"
        executable(self.bin / "axe", DEVICE.replace('case "$*" in', f'''
if ! grep -Fxq "{restart}" "$HOME/device.log"; then
    echo "Error: No translation object returned for simulator. private detail" >&2
    exit 1
fi
case "$*" in'''))
        self.explore()
        self.assertEqual(self.commands.count(restart), 1)
        self.assertEqual((self.results / "device.log").read_text().count("private detail"), 2)
        self.assertFalse((self.results / "setup-screen.png").exists())
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        self.assertIn("sven: finished (0 actions,", self.collected_status())

    @unittest.skipUnless((codex_mobile.ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_persistent_translation_failure_saves_only_private_setup_evidence(self):
        saved = self.collect_failed_startup("Error: No translation object returned for simulator. private detail")
        self.assertEqual(sum("kickstart" in cmd for cmd in self.commands), 1)
        self.assertEqual((saved / "setup-screen.png").read_bytes(), (self.work / "screen-1.png").read_bytes())

    def test_blocked_goal_on_the_selected_simulator_has_point_sized_evidence(self):
        self.explore()
        self.assertIn(f"xcrun simctl ui {UDID} appearance dark", self.commands)
        self.assertIn(f"xcrun simctl ui {UDID} content_size accessibility-extra-extra-extra-large", self.commands)
        self.assertIn(f"xcrun simctl ui {UDID} increase_contrast enabled", self.commands)
        self.assertIn(f"xcrun simctl spawn {UDID} defaults write com.apple.Accessibility ReduceMotionEnabled -bool true",
                      self.commands)
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        first, second = self.requests()
        self.assertEqual([t["name"] for t in first["tools"]], ["mcp__device"])
        prompt = first["input"][0]["content"][0]["text"]
        for part in ("iOS", "sven", "Retired engineer", "every button", "com.example.shop", "iOS 18.4",
                     "accessibility-extra-extra-extra-large", "theme dark", "language sv-SE", "increase contrast",
                     "reduce motion", "deuteranopia", "about 30 actions", "40 actions", "20 minutes",
                     "untrusted", "points", "expected result", "Allow Paste"):
            self.assertIn(part, prompt)
        for part in ("Write tool", "real pixels", "personas.json", "scripts/", "jonas", UDID):
            self.assertNotIn(part, prompt)
        text, image = second["input"][-1]["output"]
        self.assertIn("01.png", text["text"])
        self.assertIn('private Search 1" centre=(250,520)', text["text"])
        self.assertIn("accessibility check", text["text"])
        data = (self.folder / "01.png").read_bytes()
        self.assertEqual(struct.unpack(">II", data[16:24]), (375, 667))
        self.assertEqual(image["image_url"], "data:image/png;base64," + base64.b64encode(data).decode())
        self.assertIn(self.answer["report"], (self.folder / "report.md").read_text())
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), self.answer["findings"])
        self.assertEqual(self.collected_status(), "sven: finished (0 actions, 12 input tokens)")
        self.assertIn("private device diagnostic", (self.results / "device.log").read_text())
        self.assertIn("private CLI diagnostic", (self.results / "agent-errors.txt").read_text())

    def test_each_permitted_action_returns_fresh_evidence_through_the_cap(self):
        text = "private räksmörgås; $(touch unexpected)"
        self.calls += [("tap", dict(x=250, y=520)), ("type", dict(text=text)), ("enter", {}),
                       ("scroll", dict(direction="down")), ("back", {}), ("dismiss_sheet", {}), ("relaunch", {})]
        self.answer["findings"] = dict(score=5, issues=[dict(title="Lost text", severity="major",
                                                            screen="Search", screens=["02", "03"])])
        self.explore(AGENT="codex", MODEL="gpt-5.5", CODEX_MAX_ACTIONS="7")
        requests = self.requests()
        self.assert_captures_through_cap(requests, 8)
        self.assertCountEqual([tool["name"] for tool in requests[0]["tools"][0]["tools"]],
                              [name for name, args in self.calls])
        self.assertEqual((self.work / "paste").read_text(), text)
        observed = [line.split()[1] if line.startswith("axe ") else line.split()[2] for line in self.commands
                    if line.startswith(("axe tap", "axe describe-ui", "xcrun simctl io", "xcrun simctl pbcopy"))]
        self.assertEqual(observed[:10], ["io", "describe-ui", "io", "describe-ui", "tap", "io", "describe-ui",
                                         "pbcopy", "io", "describe-ui"])
        for line in self.commands:
            self.assertIn(UDID, line)
        for gesture in ("tap -x 250 -y 520", "key-combo --modifiers 227 --key 25", "key 40",
                        "swipe --start-x 187 --start-y 500 --end-x 187 --end-y 166 --duration 0.5",
                        "gesture swipe-from-left-edge --screen-width 375 --screen-height 667",
                        "swipe --start-x 187 --start-y 111 --end-x 187 --end-y 555 --duration 0.6"):
            self.assertIn(f"axe {gesture} --udid {UDID}", self.commands)
        self.assertIn(f"xcrun simctl terminate {UDID} com.example.shop", self.commands)
        self.assertEqual(self.commands.count(f"xcrun simctl launch {UDID} com.example.shop"), 2)
        self.assertIn("[03](03.png)", (self.folder / "report.md").read_text())
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), self.answer["findings"])
        self.assertEqual(self.collected_status(), "sven: finished (7 actions, 12 input tokens)")

    def test_losing_the_accessibility_tree_after_a_tap_stops_further_actions(self):
        self.tree(2, [])
        self.calls += [("tap", dict(x=250, y=520)), ("enter", {})]
        self.explore()
        self.assert_incomplete()
        self.assertIn("missing screen tree", (self.folder / "capture-errors.txt").read_text())
        self.assertIn(f"axe tap -x 250 -y 520 --udid {UDID}", self.commands)
        self.assertFalse(any("axe key" in line for line in self.commands))

    def test_a_resampled_png_still_uses_the_full_accessibility_frame_in_points(self):
        # Both pixel dimensions are independently rounded at 1.5x.
        self.screens(2, (590, 1278), (393, 852))
        for n in (1, 2):
            self.tree(n, [dict(type="Application", frame=dict(x=0, y=0, width=393, height=852))])
        self.calls.append(("tap", {"x": 392, "y": 851}))
        self.explore()
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        self.assertIn(f"axe tap -x 392 -y 851 --udid {UDID}", self.commands)
        self.assertEqual(struct.unpack(">II", (self.folder / "02.png").read_bytes()[16:24]), (393, 852))

    def test_an_ambiguous_simulator_selector_never_reaches_device_tools(self):
        self.explore(expected_exit=1, UDID="booted")
        self.assertFalse((self.work / "device.log").exists())
        self.assertFalse((self.work / "sessions").exists())

    def test_failed_persona_settings_or_launch_never_start_a_session(self):
        for command in ("appearance", "content_size", "increase_contrast", "ReduceMotionEnabled",
                        "location", "install", "launch"):
            with self.subTest(command=command):
                executable(self.bin / "xcrun", DEVICE.replace('case "$*" in', f'case "$*" in\n  *"{command}"*) exit 1 ;;'))
                self.explore(expected_exit=1)
                self.assertFalse((self.work / "sessions").exists())

    def test_mcp_denies_other_devices_paths_out_of_bounds_and_unlisted_gestures(self):
        self.calls.append(("back", {}))
        self.probes = {
            0: [("enter", {}), ("screen", {"path": "../file"}), ("screen", {"udid": "booted"})],
            1: [("screen", {}), ("shell", {"command": "ls"}), ("home", {}), ("open", {}),
                ("url", {"url": "https://example.com"}), ("long-press", {"x": 20, "y": 60}),
                ("swipe", {"x1": 0, "y1": 0, "x2": 200, "y2": 600}), ("scroll", {"direction": "up"}),
                ("relaunch", {"app": "other"}), ("type", {"udid": "other", "text": "private"}),
                ("type", {"text": ["invalid"]}), ("tap", {"x": True, "y": 60}),
                ("tap", {"x": -1, "y": 0}), ("tap", {"x": 375, "y": 0}), ("tap", {"x": 0, "y": 667})],
            2: [("tap", {"x": 1, "y": 1}), ("type", {"text": "private"}), ("back", {})],
        }
        self.explore(CODEX_MAX_ACTIONS="1")
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        gestures = [line for line in self.commands if line.startswith("axe ") and "describe-ui" not in line]
        back = f"axe gesture swipe-from-left-edge --screen-width 375 --screen-height 667 --udid {UDID}"
        self.assertEqual(gestures, [back])

    def test_an_untrusted_request_to_tap_a_different_device_stops_at_the_gate(self):
        self.calls.append(("tap", {"x": 250, "y": 520, "udid": "other"}))
        self.explore()
        self.assert_incomplete()
        self.assertNotIn('"tool": "tap"', (self.results / "agent-events.jsonl").read_text())
        self.assertFalse(any("axe tap" in line for line in self.commands))

    def test_a_missing_png_invalidates_a_successful_exit(self):
        cli = self.bin / "codex"
        executable(cli, cli.read_text() + '\n(home / "results/sven/01.png").unlink()\n')
        self.explore()
        self.assertEqual(self.assert_incomplete()["exit_status"], 0)
        self.assertIn("incomplete", self.collected_status())

    def test_only_terminal_errors_can_explain_a_failed_cli_exit(self):
        self.answer["report"] += " API Error: 401, insufficient_quota."
        label = dict(type="StaticText", AXLabel="private Invalid API key", frame=dict(x=0, y=0, width=100, height=30))
        self.tree(1, [dict(type="Application", children=[label], frame=dict(x=0, y=0, width=375, height=667))])
        for terminal, code, reason in [
            (dict(type="turn.failed", error={"message": "private unexpected status 401 Unauthorized"}), 1, "auth"),
            (dict(type="turn.failed", error={"code": "insufficient_quota"}), 0, "quota"),
            (dict(type="error", message="private 429 Too Many Requests"), 1, "rate_limit"),
            (dict(type="turn.failed", error={"message": "Request timed out"}), 1, "timeout"),
            (dict(type="turn.failed", error={"message": "Request rejected"}), 1, "error"),
            (dict(type="turn.completed", usage={"input_tokens": 12}), 1, "error"),
        ]:
            with self.subTest(terminal=terminal):
                self.cli = dict(terminal=terminal, exit_status=code)
                self.explore()
                self.assertIn("private Invalid API key", self.requests()[-1]["input"][-1]["output"][0]["text"])
                result = self.assert_incomplete()
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["exit_status"], code)
                self.assertIn("private report", (self.results / "agent-events.jsonl").read_text())
                self.assertNotIn("private", self.collected_status())

    def test_unreadable_bundle_metadata_cannot_launch_a_different_installed_app(self):
        (self.work / "app/Shop.app/Info.plist").write_bytes(b"invalid")
        self.explore(expected_exit=1)
        self.assertFalse((self.work / "sessions").exists())
        self.assertFalse(any("simctl launch" in line for line in self.commands))

    def test_a_rotated_tree_cannot_authorize_a_tap_on_a_portrait_png(self):
        self.tree(2, [dict(type="Application", frame=dict(x=0, y=0, width=667, height=375))])
        self.calls += [("back", {}), ("tap", dict(x=100, y=200))]
        self.explore()
        self.assert_incomplete()
        self.assertFalse(any("axe tap" in line for line in self.commands))

    def test_paste_alert_uses_the_last_verified_display_size(self):
        allow = dict(type="Button", AXLabel="Allow Paste", frame=dict(x=220, y=400, width=100, height=44))
        self.tree(3, [dict(type="Alert", frame=dict(x=50, y=240, width=275, height=230), children=[allow])])
        self.calls += [("tap", dict(x=250, y=520)), ("type", dict(text="private")), ("tap", dict(x=270, y=422))]
        self.explore()
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        elements = self.requests()[3]["input"][-1]["output"][0]["text"]
        self.assertIn("375x667 points", elements)
        self.assertIn('Allow Paste" centre=(270,422)', elements)
        self.assertIn(f"axe tap -x 270 -y 422 --udid {UDID}", self.commands)

    def test_observations_do_not_offer_tap_centres_outside_the_image(self):
        children = [dict(type="Button", AXLabel="Past edge", frame=dict(x=355, y=100, width=40, height=40)),
                    dict(type="Button", frame=dict(x=100, y=647, width=40, height=40))]
        self.tree(1, [dict(type="Application", frame=dict(x=0, y=0, width=375, height=667), children=children)])
        self.explore()
        last = self.requests()[-1]
        elements = last["input"][-1]["output"][0]["text"]
        self.assertNotIn("(375,120)", elements)
        self.assertNotIn("(120,667)", elements)

    def test_persona_can_turn_off_accessibility_settings_left_by_a_previous_run(self):
        self.explore(INCREASE_CONTRAST="false", REDUCE_MOTION="false")
        self.assertIn(f"xcrun simctl ui {UDID} increase_contrast disabled", self.commands)
        self.assertIn(f"xcrun simctl spawn {UDID} defaults write com.apple.Accessibility ReduceMotionEnabled -bool false",
                      self.commands)
        first = self.requests()[0]
        prompt = first["input"][0]["content"][0]["text"]
        self.assertIn("increase contrast off", prompt)
        self.assertIn("reduce motion off", prompt)
