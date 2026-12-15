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

    def explore(self, expected_exit=0, **options):
        env = dict(PATH=f"{self.bin}:{os.defpath}", HOME=str(self.work), RUNNER_TEMP=str(self.work),
                   PERSONA=self.persona, **self.settings,
                   BRIEF="AGENT_BRIEF.md", APP_ID="com.example.default", BLOCK_HOSTS="",
                   MODEL="codex:gpt-5.5", OPENAI_API_KEY="private-key", ANTHROPIC_API_KEY="private-other")
        (self.work / "device.log").unlink(missing_ok=True)
        env.update(PYTHONPATH=str(self.work))
        env.update(options)
        plan = dict(calls=self.calls, answer=self.answer, probes=self.probes, provider_error=self.provider_error)
        (self.work / "plan.json").write_text(json.dumps(plan))
        proc = subprocess.run(["bash", f"scripts/{self.platform}/run_agent.sh"], cwd=self.work, env=env,
                              text=True, capture_output=True, timeout=30)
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

    def test_actions_and_collection_report_only_known_token_counts_and_ignore_app_errors(self):
        cli = self.bin / "codex"
        executable(cli, cli.read_text().replace('usage={"input_tokens": 12}', '''usage={
            "input_tokens": 1785, "cached_input_tokens": 0, "output_tokens": 235,
            "reasoning_output_tokens": 70, "cache_write_input_tokens": -1,
            "total_tokens": True, "num_turns": 17, "total_cost_usd": 22, "private": 42}'''))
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
