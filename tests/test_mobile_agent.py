"""Offline persona runs through the Android and iOS shell entry points."""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from agent_permissions import BUILTIN_TOOLS, READ_RULES  # noqa: E402

DEVICE = """#!/bin/sh
echo "$(basename "$0") $*" >> "$RUNNER_TEMP/device.log"
case "$ANTHROPIC_API_KEY$ANTHROPIC_AUTH_TOKEN$CLAUDE_CODE_OAUTH_TOKEN$LLM_API_KEY$OPENAI_API_KEY" in
  *private-*) touch "$RUNNER_TEMP/credential-leaked" ;;
esac
case "$*" in
  "shell getprop persist.sys.locale") echo "$LOCALE" ;;
  "dump packagename app.apk") echo com.example.shop ;;
  "exec-out cat "*) echo '<?xml version="1.0"?><hierarchy><node package="com.example.shop" class="android.widget.EditText" text="Search" bounds="[10,20][90,100]"/></hierarchy>' ;;
esac
"""

# The map maker sees a search field and no way forward. No Pillow or emulator required.
SCREEN = """import subprocess, sys
from pathlib import Path
tree = subprocess.check_output(["adb", "exec-out", "cat", "/data/local/tmp/ui.xml"])
(Path(sys.argv[1]) / (sys.argv[2] + ".xml")).write_bytes(tree)
"""

CLAUDE = """#!/usr/bin/env python3
import argparse, json, os, subprocess, sys
from pathlib import Path

parser = argparse.ArgumentParser()
for flag in ("-p", "--model", "--max-turns", "--output-format", "--tools", "--allowedTools"):
    parser.add_argument(flag, required=True)
args = parser.parse_args()
with open("claude.jsonl", "a") as log:
    print(json.dumps({"args": vars(args), "env": dict(os.environ)}), file=log)

# Emulate Claude Code's subprocess credential scrub for Bash tools.
if os.getenv("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB") == "1":
    for name in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "LLM_API_KEY"):
        os.environ.pop(name, None)

if os.environ.get("REFUSE_KEY"):
    print('{"type":"result","is_error":true,"result":"private failure"}')
    print("Invalid API key: private diagnostic", file=sys.stderr)
    sys.exit(17)

if "PLATFORM=android" in args.p:
    subprocess.run(["adb", "shell", "input", "tap", "50", "60"], check=True)
else:
    subprocess.run(["bash", "scripts/ios/gesture.sh", "tap", "50", "60"], check=True, stdout=subprocess.DEVNULL)
folder = Path("results") / os.environ["PERSONA"]
if str(folder / "agent") in args.p:
    folder /= "agent"
(folder / "report.md").write_text("private report")
(folder / "findings.json").write_text('{"score": 8, "issues": []}')
print(json.dumps({"type": "result", "subtype": "success", "num_turns": 7,
                  "result": "private result", "modelUsage": {args.model: {"outputTokens": 11}}}))
print("private diagnostic", file=sys.stderr)
"""


def executable(path, script):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(script)
    path.chmod(0o755)


def kept_map_and_trace(work):
    (work / "traces/anna").mkdir(parents=True)
    (work / "traces/map.json").write_text('{"app_id":"com.example.shop","screens":[]}')
    (work / "traces/anna/shop.trace.json").write_text(json.dumps({
        "id": "shop", "steps": [{"action": {"kind": "launchApp", "appId": "com.example.shop"}}],
    }))
    (work / ".ecr").mkdir()
    executable(work / "bin/node", """#!/usr/bin/env python3
import sys
from pathlib import Path
if "--report" in sys.argv:
    report = Path(sys.argv[sys.argv.index("--report") + 1])
    report.write_text('{"traces":[{"recorded":"pass","replays":[{"outcome":"pass","durationMs":10}]}]}')
""")


class MobileAgent(unittest.TestCase):
    def run_mobile(self, platform, expected_exit=0, **settings):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)
        shutil.copytree(ROOT / "scripts", work / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (work / "scripts/android/screen.py").write_text(SCREEN)
        shutil.copy(ROOT / "personas.json", work)
        binaries = work / "bin"
        executable(binaries / "claude", CLAUDE)
        executable(binaries / "sleep", "#!/bin/sh\nexit 0\n")
        (binaries / "python3").symlink_to(sys.executable)
        for name in ("adb", "xcrun", "axe"):
            executable(binaries / name, DEVICE)
        executable(work / "sdk/build-tools/34/aapt2", DEVICE)
        (work / "app/Shop.app").mkdir(parents=True)
        env = dict(PATH=f"{binaries}:{os.defpath}", HOME=str(work), RUNNER_TEMP=str(work),
                   ANDROID_HOME=str(work / "sdk"), APP_ID="com.example.default", BLOCK_HOSTS="",
                   GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(work / "summary"),
                   PERSONA="anna", DEVICE="Nexus 5", LOCALE="en-GB", GEO="51.5,-0.1",
                   BRIEF="briefs/improve.md", THEME="dark", INCREASE_CONTRAST="true")
        env.update(settings)
        if env.get("REPLAY_TRACES"):
            kept_map_and_trace(work)
        (work / "app/Shop.app/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": env["APP_ID"]}))
        proc = subprocess.run(["bash", f"scripts/{platform}/run_agent.sh"], cwd=work, env=env,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, expected_exit, proc.stdout + proc.stderr)
        self.results = work / "results"
        self.folder = self.results / env["PERSONA"]
        self.assertFalse((work / "credential-leaked").exists(), "Device helpers inherited a model credential")
        device = work / "device.log"
        self.device = device.read_text().splitlines() if device.exists() else []
        self.summary = (work / "summary").read_text() if (work / "summary").exists() else ""
        self.public = proc.stdout + proc.stderr + self.summary
        self.assertNotIn("private", self.public)
        log = work / "claude.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        for call in calls:
            self.assertNotIn("private", str(call["args"]))
        return calls

    def check_cli(self, call, platform, turns=400):
        args = call["args"]
        self.assertEqual(args["max_turns"], str(turns))
        self.assertEqual(args["output_format"], "json")
        self.assertCountEqual(args["tools"].split(","), BUILTIN_TOOLS)
        self.assertEqual(call["env"]["FORCE_PROMPT_CACHING_5M"], "1")
        gesture = "adb" if platform == "android" else "bash scripts/ios/gesture.sh"
        self.assertCountEqual(args["allowedTools"].split(","), [
            f"Bash({gesture}:*)", f"Bash(python3 scripts/{platform}/screen.py:*)",
            f"Bash(python3 scripts/{platform}/type.py:*)", "Bash(sleep:*)", "Bash(ls:*)", "Bash(mkdir:*)",
            *READ_RULES, "Write(./results/**)", "Edit(./results/**)",
        ])

    def check_results(self, persona):
        self.assertEqual((self.folder / "report.md").read_text(), "private report")
        self.assertEqual(json.loads((self.folder / "findings.json").read_text()), {"score": 8, "issues": []})
        self.assertEqual(json.loads((self.results / "agent-output.json").read_text())["result"], "private result")
        self.assertEqual((self.results / "agent-errors.txt").read_text().strip(), "private diagnostic")
        self.assertIn(f"{persona}: finished (7 turns)", self.summary)
        self.assertIn("Agent finished (exit 0)", self.public)

    def test_android_default_model_uses_the_installed_package_and_records_the_tap(self):
        call, = self.run_mobile("android", FONT_SCALE="1.3", NETWORK="flaky", CLAUDE_CODE_OAUTH_TOKEN="private-oauth")
        self.check_cli(call, "android")
        args = call["args"]
        self.assertEqual(args["model"], "sonnet")
        self.assertEqual(call["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "private-oauth")
        self.assertEqual(call["env"]["APP_ID"], "com.example.shop")
        for detail in ("briefs/improve.md", "personas.json", "PERSONA=anna", "PLATFORM=android",
                       "APP_ID=com.example.shop", "Nexus 5", "font scale x1.3", "theme dark",
                       "high contrast text on", "flaky network", "language en-GB"):
            self.assertIn(detail, args["p"])
        self.assertIn("adb shell settings put system font_scale 1.3", self.device)
        self.assertIn("adb shell cmd uimode night yes", self.device)
        self.assertIn("adb shell settings put secure high_text_contrast_enabled 1", self.device)
        self.assertIn("adb emu network delay 500:3000", self.device)
        self.assertIn("adb emu geo fix -0.1 51.5", self.device)
        self.assertIn("adb shell monkey -p com.example.shop -c android.intent.category.LAUNCHER 1", self.device)
        self.assertIn("adb shell input tap 50 60", self.device)
        self.assertIn("\tadb\tshell\tinput\ttap\t50\t60", (self.folder / "actions.tsv").read_text())
        trace = json.loads((self.folder / "trace.json").read_text())
        self.assertEqual(trace["steps"][-1]["action"]["kind"], "tapOn")
        self.assertEqual(trace["provenance"]["model"], "sonnet")
        self.check_results("anna")

    def test_ios_explicit_claude_model_uses_the_configured_simulator(self):
        call, = self.run_mobile("ios", UDID="SIM-42", PERSONA="jonas", DEVICE="iPad Air 11-inch (M2)",
                                LOCALE="de-DE", GEO="52.52,13.405", TEXT_SIZE="accessibility-extra-large",
                                REDUCE_MOTION="true", COLOR_FILTER="deuteranopia", BRIEF="briefs/reproduce.md",
                                MODEL="opus", ANTHROPIC_API_KEY="private-key")
        self.check_cli(call, "ios")
        self.assertEqual(call["args"]["model"], "opus")
        self.assertEqual(call["env"]["ANTHROPIC_API_KEY"], "private-key")
        self.assertEqual(call["env"]["COLOR_FILTER"], "deuteranopia")
        for detail in ("briefs/reproduce.md", "personas.json", "PERSONA=jonas", "PLATFORM=ios",
                       "APP_ID=com.example.default", "iPad Air 11-inch (M2)", "text size accessibility-extra-large",
                       "theme dark", "increase contrast on", "reduce motion on", "color filter deuteranopia",
                       "language de-DE", "UDID is set", "under the notch or home bar"):
            self.assertIn(detail, call["args"]["p"])
        self.assertIn("xcrun simctl ui SIM-42 appearance dark", self.device)
        self.assertIn("xcrun simctl ui SIM-42 content_size accessibility-extra-large", self.device)
        self.assertIn("xcrun simctl ui SIM-42 increase_contrast enabled", self.device)
        self.assertIn("xcrun simctl spawn SIM-42 defaults write com.apple.Accessibility ReduceMotionEnabled -bool true",
                      self.device)
        self.assertIn("xcrun simctl location SIM-42 set 52.52,13.405", self.device)
        self.assertIn("xcrun simctl launch SIM-42 com.example.default", self.device)
        self.assertIn("axe tap -x 50 -y 60 --udid SIM-42", self.device)
        self.check_results("jonas")

    def test_compatible_provider_uses_its_own_model_and_key_on_both_platforms(self):
        for platform, persona in (("android", "anna"), ("ios", "jonas")):
            with self.subTest(platform=platform):
                call, = self.run_mobile(platform, PERSONA=persona, UDID="SIM-42", MODEL="vendor/vision",
                                        LLM_BASE_URL="https://provider.example/api/", LLM_API_KEY="private-provider",
                                        CLAUDE_CODE_OAUTH_TOKEN="private-oauth", ANTHROPIC_API_KEY="private-key")
                self.check_cli(call, platform)
                self.assertEqual(call["args"]["model"], "vendor/vision")
                env = call["env"]
                self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://provider.example/api")
                self.assertEqual(env["ANTHROPIC_AUTH_TOKEN"], "private-provider")
                self.assertFalse(env.get("ANTHROPIC_API_KEY"))
                self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", env)
                for slot in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                             "ANTHROPIC_DEFAULT_HAIKU_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"):
                    self.assertEqual(env[slot], "vendor/vision")
                self.check_results(persona)

    def test_missing_provider_key_stops_before_the_cli_even_with_claude_credentials(self):
        calls = self.run_mobile("android", expected_exit=1, MODEL="vendor/vision",
                                LLM_BASE_URL="https://provider.example/api", CLAUDE_CODE_OAUTH_TOKEN="private-oauth")
        self.assertEqual(calls, [])
        self.assertIn("LLM_API_KEY", self.public)

    def test_planned_claude_mission_requires_a_claude_credential(self):
        for platform in ("android", "ios"):
            with self.subTest(platform=platform):
                calls = self.run_mobile(platform, expected_exit=1, AGENT="claude", UDID="SIM-42",
                                        OPENAI_API_KEY="private-other")
                self.assertEqual(calls, [])
                self.assertIn("ANTHROPIC_API_KEY", self.public)

    def test_cli_failure_keeps_diagnostics_private_and_reports_the_exit_code_without_failing_the_job(self):
        self.run_mobile("ios", UDID="SIM-42", PERSONA="jonas", REFUSE_KEY="1", ANTHROPIC_API_KEY="private-key")
        self.assertIn("Agent finished (exit 17)", self.public)
        self.assertIn("::error title=jonas could not sign in to the model API::", self.public)
        self.assertIn("gh secret set ANTHROPIC_API_KEY", self.public)
        self.assertIn("jonas: could not sign in to the model API", self.summary)
        self.assertIn("private failure", (self.results / "agent-output.json").read_text())
        self.assertIn("private diagnostic", (self.results / "agent-errors.txt").read_text())

    def test_assisted_mapping_tries_haiku_then_the_selected_model_with_separate_traces(self):
        calls = self.run_mobile("android", MAP="robot+haiku", MODEL="opus", CLAUDE_CODE_OAUTH_TOKEN="private-oauth")
        self.assertEqual([call["args"]["model"] for call in calls], ["haiku", "opus"], self.public)
        for call, folder in zip(calls, ("agent-haiku", "agent")):
            self.check_cli(call, "android", turns=200)
            self.assertIn("briefs/map.md", call["args"]["p"])
            self.assertIn("results/anna/agent", call["args"]["p"])
            trace = json.loads((self.folder / folder / "trace.json").read_text())
            self.assertEqual(trace["provenance"]["model"], call["args"]["model"])
        stats = json.loads((self.folder / "map-stats.json").read_text())
        self.assertEqual(stats["haiku_first"]["num_turns"], 7)
        self.assertEqual(stats["agent"]["num_turns"], 7)

    def test_changes_compares_the_map_and_replays_once_without_a_model_or_key(self):
        calls = self.run_mobile("android", MAP="changes", REPLAY_TRACES="traces", REPLAY_TIMES="5",
                                LLM_BASE_URL="https://provider.example/api")
        self.assertEqual(calls, [])
        self.assertFalse((self.results / "agent-output.json").exists())
        changes = json.loads((self.folder / "changes-map/changes.json").read_text())
        self.assertEqual(len(changes["new"]), 1)
        replay = json.loads((self.folder / "replays.json").read_text())
        self.assertEqual(replay["times"], 1)
        self.assertEqual(replay["traces"][0]["status"], "replayed")
        self.assertLess(self.public.index("changes: 1 new screen"), self.public.index("replays: shop"))
