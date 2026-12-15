"""Offline Android persona runs through the real shell, gate and stdio MCP server."""
import base64
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/codex"


def png(width, height, shade):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    pixels = zlib.compress((b"\0" + bytes([shade]) * width) * height)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


def executable(path, source):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    path.chmod(0o755)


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


class AndroidExploration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.results = self.work / "results"
        self.folder = self.results / "anna"
        self.bin = self.work / "bin"
        shutil.copytree(ROOT / "scripts", self.work / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for path in ("AGENT_BRIEF.md", "personas.json"):
            shutil.copy(ROOT / path, self.work)
        executable(self.bin / "adb", ADB)
        executable(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        executable(self.bin / "claude", "#!/bin/sh\necho private Claude invoked >&2\ntouch unexpected\n")
        executable(self.work / "sdk/build-tools/34/aapt2", "#!/bin/sh\necho com.example.shop\n")
        executable(self.bin / "python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        executable(self.bin / "codex", f"#!{sys.executable}\n" + (FIXTURES / "cli.py").read_text())
        shutil.copy(FIXTURES / "provider.py", self.work / "sitecustomize.py")
        for n in range(1, 6):
            (self.work / f"screen-{n}.png").write_bytes(png(1080, 1920, n * 40))
        # The default suite also runs on bare Python without Pillow.
        try:
            import PIL.Image  # noqa: F401
        except ImportError:
            (self.work / "scripts/PIL").mkdir()
            for n in range(1, 6):
                (self.work / f"half-{n}.png").write_bytes(png(540, 960, n * 40))
            (self.work / "scripts/PIL/Image.py").write_text("""
import shutil
from pathlib import Path
class open:
    size = (1080, 1920)
    def __init__(self, data): assert data.read(4) == b'\\x89PNG'
    def convert(self, mode): return self
    def resize(self, size):
        assert size == (540, 960)
        return self
    def save(self, path):
        number = Path("count").read_text().strip()
        shutil.copy(f"half-{number}.png", path)
""")
        self.calls: list[tuple[str, dict]] = [("screen", {})]
        self.probes: dict = {}
        self.answer = dict(report="## private report\nAccount creation blocked at launch.", screens=["01"],
                           findings=dict(score=4, issues=[]))

    def explore(self, expected_exit=0, **options):
        env = dict(PATH=f"{self.bin}:{os.defpath}", HOME=str(self.work), RUNNER_TEMP=str(self.work),
                   ANDROID_HOME=str(self.work / "sdk"), ANDROID_SERIAL="emulator-5572",
                   PERSONA="anna", DEVICE="Nexus 5", LOCALE="en-GB", GEO="51.5,-0.1",
                   THEME="dark", INCREASE_CONTRAST="true", FONT_SCALE="1.3", NETWORK="flaky",
                   BRIEF="AGENT_BRIEF.md", APP_ID="com.example.default", BLOCK_HOSTS="",
                   MODEL="codex:gpt-5.5", OPENAI_API_KEY="private-key", ANTHROPIC_API_KEY="private-other")
        (self.work / "device.log").unlink(missing_ok=True)
        env.update(PYTHONPATH=str(self.work))
        env.update(options)
        (self.work / "plan.json").write_text(json.dumps(dict(calls=self.calls, answer=self.answer, probes=self.probes)))
        proc = subprocess.run(["bash", "scripts/android/run_agent.sh"], cwd=self.work, env=env,
                              text=True, capture_output=True, timeout=30)
        self.public = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, expected_exit, self.public)
        self.assertNotIn("private", self.public)
        self.assertFalse((self.work / "unexpected").exists())
        if (self.work / "device.log").exists():
            self.assertEqual((self.work / "leaks").read_text(), "")
            self.commands = (self.work / "device.log").read_text().splitlines()
            self.assertTrue(all(line.startswith("emulator-5572 ") for line in self.commands))

    def collected_status(self):
        return subprocess.check_output([sys.executable, "scripts/agent_status.py", "results/agent-output.json",
                                        "results/agent-errors.txt", "anna"], cwd=self.work, env={}, text=True).strip()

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

    def assert_incomplete(self):
        self.assertIn("::warning::", self.public)
        self.assertIn("incomplete", self.public)
        for filename in ("report.md", "findings.json"):
            self.assertFalse((self.folder / filename).exists())
        status = json.loads((self.results / "agent-output.json").read_text())
        self.assertEqual(status["status"], "incomplete")
        self.assertEqual(status["agent"], "codex")
        return status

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

    def test_invalid_report_findings_or_references_never_publish_either_file(self):
        issue = dict(title="Broken", severity="major", screen="Home", screens=["01"])
        original = self.answer
        changes: list[dict] = [dict(report="  "), dict(report="See [link](02.png)"), dict(screens=[]),
                       dict(screens=["../01"]), dict(findings={"score": True, "issues": []}),
                       dict(findings={"score": 11, "issues": []}), dict(findings={"score": 4}),
                       dict(findings={"score": 4, "issues": [dict(issue, severity="high")]}),
                       dict(findings={"score": 4, "issues": [dict(issue, screens=["02"])]}),
                       dict(findings={"score": 4, "issues": [dict(issue, screens=[])]})]
        for change in changes:
            with self.subTest(change=change):
                self.answer = dict(original, **change)
                self.explore()
                self.assertEqual(self.assert_incomplete()["exit_status"], 0)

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

    def test_timeout_preserves_partial_diagnostics_without_releasing_a_report(self):
        # Expire the mission clock as the CLI prepares to report, without waiting 20 minutes.
        cli = self.bin / "codex"
        executable(cli, cli.read_text().replace('        emit("turn.completed",', '''
        import signal, time
        os.kill(os.getppid(), signal.SIGALRM)
        time.sleep(3)
        emit("turn.completed",'''))
        self.explore()
        self.assert_incomplete()
        self.assertIn("timed out", self.public)
        self.assertTrue((self.folder / "01.png").exists())
        self.assertIn("private CLI diagnostic", (self.results / "agent-errors.txt").read_text())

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
