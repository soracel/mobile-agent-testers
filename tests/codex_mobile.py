"""Offline persona runs through the mobile entry points with a stand-in CLI and provider."""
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
from test_results_pipeline import FAKE_GH, new_key, run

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


class Exploration(unittest.TestCase):
    platform: str
    persona: str
    settings: dict

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.results = self.work / "results"
        self.folder = self.results / self.persona
        self.bin = self.work / "bin"
        shutil.copytree(ROOT / "scripts", self.work / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for path in ("AGENT_BRIEF.md", "personas.json"):
            shutil.copy(ROOT / path, self.work)
        executable(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        executable(self.bin / "claude", "#!/bin/sh\necho private Claude invoked >&2\ntouch unexpected\n")
        executable(self.bin / "python3", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        executable(self.bin / "codex", f"#!{sys.executable}\n" + (FIXTURES / "cli.py").read_text())
        shutil.copy(FIXTURES / "provider.py", self.work / "sitecustomize.py")
        self.calls: list[tuple[str, dict]] = [("screen", {})]
        self.probes: dict = {}
        self.answer: dict = dict(report="## private report\nAccount creation blocked at launch.", screens=["01"],
                                 findings=dict(score=4, issues=[]))
        self.provider_error: dict = {}
        self.cli: dict = {}

    def screens(self, count, raw: tuple[int, int], resized: tuple[int, int]):
        for n in range(1, count + 1):
            (self.work / f"screen-{n}.png").write_bytes(png(*raw, n * 25))
        # The default suite also runs on bare Python without Pillow.
        try:
            import PIL.Image  # noqa: F401
        except ImportError:
            pillow = self.work / "scripts" / self.platform / "PIL"
            pillow.mkdir(exist_ok=True)
            for n in range(1, count + 1):
                (self.work / f"resized-{n}.png").write_bytes(png(*resized, n * 25))
            (pillow / "Image.py").write_text(f"""
import shutil
from pathlib import Path
class open:
    size = {raw}
    def __init__(self, data):
        header = data.read(4) if hasattr(data, "read") else Path(data).read_bytes()[:4]
        assert header == b'\\x89PNG'
    def convert(self, mode, matrix=None): return self
    def resize(self, size):
        assert size == {resized}
        return self
    def save(self, path):
        number = Path("count").read_text().strip()
        shutil.copy(f"resized-{{number}}.png", path)
""")

    def explore(self, expected_exit=0, *, workflow=None, **options):
        env = dict(PATH=f"{self.bin}:{os.defpath}", HOME=str(self.work), RUNNER_TEMP=str(self.work))
        if workflow:
            # The Simulator boot step sets these variables via GITHUB_ENV.
            for name in ("UDID", "DEVICE"):
                if name in self.settings:
                    env[name] = self.settings[name]
            env.update(workflow["env"])
            command = ["bash", "-e", "-c", workflow["run"]]
        else:
            env.update(PERSONA=self.persona, **self.settings,
                       BRIEF="AGENT_BRIEF.md", APP_ID="com.example.default", BLOCK_HOSTS="",
                       MODEL="codex:gpt-5.5", OPENAI_API_KEY="private-key", ANTHROPIC_API_KEY="private-other")
            command = ["bash", f"scripts/{self.platform}/run_agent.sh"]
        (self.work / "device.log").unlink(missing_ok=True)
        env.update(PYTHONPATH=str(self.work))
        env.update(options)
        plan = dict(calls=self.calls, answer=self.answer, probes=self.probes, provider_error=self.provider_error,
                    cli=self.cli)
        (self.work / "plan.json").write_text(json.dumps(plan))
        proc = subprocess.run(command, cwd=self.work, env=env, text=True, capture_output=True, timeout=30)
        self.public = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, expected_exit, self.public)
        self.assertNotIn("private", self.public)
        self.assertFalse((self.work / "unexpected").exists())
        if (self.work / "device.log").exists():
            self.assertEqual((self.work / "leaks").read_text(), "")
            self.commands = (self.work / "device.log").read_text().splitlines()

    def collected_status(self):
        return subprocess.check_output([sys.executable, "scripts/agent_status.py", "results/agent-output.json",
                                        "results/agent-errors.txt", self.persona], cwd=self.work, env={}, text=True).strip()

    def requests(self):
        return [json.loads(line) for line in (self.work / "requests.jsonl").read_text().splitlines()]

    def prepare_collection(self):
        self.key = new_key(self.work / "key.pem")
        run(["openssl", "pkey", "-in", self.key, "-pubout", "-out", self.work / "results_public.pem"])
        self.artifacts = self.work / "artifacts"
        self.artifacts.mkdir()
        self.job = self.work / "job.md"

    def upload(self, persona, command, path, name):
        encrypted = run(command, cwd=self.work)
        self.assertNotIn("private", encrypted.stdout + encrypted.stderr)
        upload = self.artifacts / name
        (self.work / path).rename(upload)
        self.assertCountEqual([p.name for p in upload.iterdir()], [f"{persona}.key.bin", f"{persona}.tgz.enc"])
        for ciphertext in upload.iterdir():
            self.assertNotIn(b"private", ciphertext.read_bytes())

    def collect(self):
        executable(self.bin / "gh", FAKE_GH)
        out = self.work / "collected"
        env = dict(PATH=f"{self.bin}:{os.environ['PATH']}", FAKE_ARTIFACTS=str(self.artifacts), HOME=str(self.work))
        collected = run(["bash", "scripts/collect.sh", "123", self.key, out], cwd=self.work, env=env)
        self.assertNotIn("private", collected.stdout + collected.stderr + self.job.read_text())
        return out, collected.stdout, (out / "SUMMARY.md").read_text()

    def dispatch(self, **credentials):
        inputs = dict(model="codex:gpt-5.5", android_personas="anna", ios_personas="sven", block_hosts="")
        limits = dict(CODEX_MAX_ACTIONS="1", CODEX_TIMEOUT_MINUTES="7")
        request = dict(inputs=inputs, vars=limits, credentials=credentials)
        result = run(["node", "tests/test_workflow.mjs", "--dispatch"], cwd=ROOT, input=json.dumps(request))
        return json.loads(result.stdout)["testers"][self.persona]

    @unittest.skipUnless((ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_dispatch_cannot_use_claude_credentials_or_a_different_cli_for_codex(self):
        self.explore(expected_exit=1, workflow=self.dispatch(ANTHROPIC_API_KEY="private-other"))
        self.assertIn("OPENAI_API_KEY", self.public)
        self.assertFalse((self.work / "sessions").exists())
        executable(self.bin / "codex", "#!/bin/sh\necho 'codex-cli 0.177.2'\n")
        self.explore(expected_exit=1, workflow=self.dispatch(OPENAI_API_KEY="private-key"))
        self.assertIn("0.177.1", self.public)
        self.assertFalse((self.work / "requests.jsonl").exists())

    @unittest.skipUnless((ROOT / "tests/node_modules/@actions/expressions").is_dir(), "workflow dependencies")
    def test_dispatch_with_only_openai_credentials_through_encrypted_collection(self):
        workflow = self.dispatch(OPENAI_API_KEY="private-key")
        # The npm launcher uses /usr/bin/env node. On a hosted Mac, Node
        # is installed outside the system PATH.
        executable(self.bin / "node", f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        executable(self.bin / "codex", "#!/usr/bin/env node\n" + (FIXTURES / "cli.py").read_text())
        self.prepare_collection()
        self.calls.append(("type", {"text": "private typed data"}))
        if self.platform == "ios":
            self.answer["screens"] = ["99"]
        self.explore(workflow=workflow, GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(self.job))
        requests = self.requests()
        self.assert_captures_through_cap(requests, 2)
        self.assertEqual(requests[0]["model"], "gpt-5.5")
        self.assertIn("7 minutes", requests[0]["input"][0]["content"][0]["text"])
        self.upload(self.persona, ["bash", "-e", "-c", workflow["encrypt"]], workflow["path"], workflow["artifact"])
        out, log, summary = self.collect()
        outcome = "finished" if self.platform == "android" else "incomplete"
        line = f"{self.persona}: {outcome} (1 action, 12 input tokens)"
        for output in (self.job.read_text(), log, summary):
            self.assertIn(line, output)
        saved = out / self.persona / "results"
        self.assertIn("private typed data", (saved / "agent-events.jsonl").read_text())
        self.assertTrue((saved / self.persona / "02.png").exists())
        if self.platform == "ios":
            self.assertIn("::warning", self.public)
            self.assertFalse((saved / self.persona / "report.md").exists())
        else:
            self.assertIn("private report", (saved / self.persona / "report.md").read_text())

    def assert_captures_through_cap(self, requests, count):
        self.assertEqual(len(requests), count + 1, self.public)
        self.assertEqual(requests[-1]["tools"], [])
        images = set()
        for n, request in enumerate(requests[1:], 1):
            elements, image = request["input"][-1]["output"]
            self.assertIn(f"{n:02}.png", elements["text"])
            self.assertIn(f'private Search {n}"', elements["text"])
            images.add(image["image_url"])
            self.assertEqual(base64.b64decode(image["image_url"].split(",")[1]),
                             (self.folder / f"{n:02}.png").read_bytes())
        self.assertEqual(len(images), count)

    def assert_incomplete(self):
        self.assertIn("::warning", self.public)
        self.assertIn("incomplete", self.public)
        for filename in ("report.md", "findings.json"):
            self.assertFalse((self.folder / filename).exists())
        status = json.loads((self.results / "agent-output.json").read_text())
        self.assertEqual(status["status"], "incomplete")
        self.assertEqual(status["agent"], "codex")
        return status

    def test_unavailable_private_log_stops_setup_before_device_commands(self):
        (self.results / "device.log").mkdir(parents=True)
        self.explore(expected_exit=1)
        self.assertFalse((self.work / "device.log").exists())
        self.assertFalse((self.work / "sessions").exists())

    def test_delayed_setup_cannot_consume_the_time_reserved_for_collection(self):
        self.explore(expected_exit=1, GITHUB_ACTIONS="true", CODEX_JOB_STARTED="1")
        self.assertIn("CODEX_TIMEOUT_MINUTES", self.public)
        self.assertFalse((self.work / "sessions").exists())

    def test_actions_and_collection_report_only_known_token_counts_and_ignore_app_errors(self):
        self.cli["terminal"] = dict(type="turn.completed", usage={
            "input_tokens": 1785, "cached_input_tokens": 0, "output_tokens": 235,
            "reasoning_output_tokens": 70, "cache_write_input_tokens": -1,
            "total_tokens": True, "num_turns": 17, "total_cost_usd": 22, "private": 42})
        self.answer["report"] += " API Error: 401. Insufficient quota."
        self.calls.append(("type", {"text": "private API Error: 429"}))
        summary = self.work / "job.md"
        self.explore(GITHUB_ACTIONS="true", GITHUB_STEP_SUMMARY=str(summary))
        result = json.loads((self.results / "agent-output.json").read_text())
        self.assertEqual(result["usage"], dict(input_tokens=1785, cached_input_tokens=0,
                                               output_tokens=235, reasoning_output_tokens=70))
        line = (f"{self.persona}: finished (1 action, 1785 input tokens, 0 cached input tokens, "
                "235 output tokens, 70 reasoning output tokens)")
        self.assertEqual(self.collected_status(), line)
        self.assertEqual(summary.read_text().strip(), "Agent " + line)
        self.assertIn(line, self.public)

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

    def test_timeout_preserves_partial_diagnostics_without_releasing_a_report(self):
        # Expire the mission clock as the CLI prepares to report, without waiting 20 minutes.
        self.cli["timeout"] = True
        self.explore()
        self.assert_incomplete()
        self.assertIn("timed out", self.public)
        self.assertTrue((self.folder / "01.png").exists())
        self.assertIn("private CLI diagnostic", (self.results / "agent-errors.txt").read_text())
