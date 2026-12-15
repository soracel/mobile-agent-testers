"""Offline iOS persona runs through the real shell, gate and stdio MCP server."""
import base64
import json
from pathlib import Path
import plistlib
import struct
import sys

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
    n=$(grep -c ' screenshot ' "$HOME/device.log")
    echo "$n" > "$HOME/count"
    cp "$HOME/screen-$n.png" "$6" ;;
  "describe-ui "*)
    n=$(cat "$HOME/count")
    echo '[{"type":"Application","frame":{"x":0,"y":0,"width":375,"height":667},"children":[
      {"type":"Button","AXLabel":"private Search '$n'","frame":{"x":220,"y":500,"width":60,"height":40}}]}]' ;;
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

    def test_blocked_goal_on_the_selected_simulator_has_point_sized_evidence(self):
        self.explore()
        self.assertIn(f"xcrun simctl ui {UDID} appearance dark", self.commands)
        self.assertIn(f"xcrun simctl ui {UDID} content_size accessibility-extra-extra-extra-large", self.commands)
        self.assertIn(f"xcrun simctl ui {UDID} increase_contrast enabled", self.commands)
        self.assertIn(f"xcrun simctl spawn {UDID} defaults write com.apple.Accessibility ReduceMotionEnabled -bool true",
                      self.commands)
        self.assertEqual((self.work / "sessions").read_text().splitlines(), ["gpt-5.5"])
        first, second = [json.loads(line) for line in (self.work / "requests.jsonl").read_text().splitlines()]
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
        self.assertEqual(self.collected_status(), "sven: finished (0 actions)")
        self.assertIn("private device diagnostic", (self.results / "device.log").read_text())
        self.assertIn("private CLI diagnostic", (self.results / "agent-errors.txt").read_text())

    def test_each_permitted_action_returns_fresh_evidence_through_the_cap(self):
        text = "private räksmörgås; $(touch unexpected)"
        self.calls += [("tap", dict(x=250, y=520)), ("type", dict(text=text)), ("enter", {}),
                       ("scroll", dict(direction="down")), ("back", {}), ("dismiss-sheet", {}), ("relaunch", {})]
        self.answer["findings"] = dict(score=5, issues=[dict(title="Lost text", severity="major",
                                                            screen="Search", screens=["02", "03"])])
        self.explore(AGENT="codex", MODEL="gpt-5.5", CODEX_MAX_ACTIONS="7")
        requests = [json.loads(line) for line in (self.work / "requests.jsonl").read_text().splitlines()]
        self.assertEqual(len(requests), 9, self.public)
        self.assertCountEqual([tool["name"] for tool in requests[0]["tools"][0]["tools"]],
                              [name for name, args in self.calls])
        self.assertEqual(requests[-1]["tools"], [])
        images = set()
        for n, request in enumerate(requests[1:], 1):
            elements, image = request["input"][-1]["output"]
            self.assertIn(f"{n:02}.png", elements["text"])
            self.assertIn(f'private Search {n}"', elements["text"])
            images.add(image["image_url"])
            self.assertEqual(base64.b64decode(image["image_url"].split(",")[1]),
                             (self.folder / f"{n:02}.png").read_bytes())
        self.assertEqual(len(images), 8)
        self.assertEqual((self.work / "paste").read_text(), text)
        observed = [line.split()[1] if line.startswith("axe ") else line.split()[2] for line in self.commands
                    if line.startswith(("axe tap", "axe describe-ui", "xcrun simctl io", "xcrun simctl pbcopy"))]
        self.assertEqual(observed[:8], ["io", "describe-ui", "tap", "io", "describe-ui", "pbcopy", "io", "describe-ui"])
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
        self.assertEqual(self.collected_status(), "sven: finished (7 actions)")

    def test_losing_the_accessibility_tree_after_a_tap_stops_further_actions(self):
        executable(self.bin / "axe", DEVICE.replace('    n=$(cat "$HOME/count")', '''
    n=$(cat "$HOME/count")
    if [ "$n" = 2 ]; then echo '[]'; exit 0; fi'''))
        self.calls += [("tap", dict(x=250, y=520)), ("enter", {})]
        self.explore()
        self.assert_incomplete()
        self.assertIn(f"axe tap -x 250 -y 520 --udid {UDID}", self.commands)
        self.assertFalse(any("axe key" in line for line in self.commands))

    def test_a_resampled_png_still_uses_the_full_accessibility_frame_in_points(self):
        self.screens(2, (562, 1000), (375, 667))
        self.calls.append(("tap", {"x": 374, "y": 666}))
        self.explore()
        self.assertTrue((self.folder / "report.md").exists(), self.public)
        self.assertIn(f"axe tap -x 374 -y 666 --udid {UDID}", self.commands)
        self.assertEqual(struct.unpack(">II", (self.folder / "02.png").read_bytes()[16:24]), (375, 667))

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

    def test_unreadable_bundle_metadata_cannot_launch_a_different_installed_app(self):
        (self.work / "app/Shop.app/Info.plist").write_bytes(b"invalid")
        self.explore(expected_exit=1)
        self.assertFalse((self.work / "sessions").exists())
        self.assertFalse(any("simctl launch" in line for line in self.commands))
