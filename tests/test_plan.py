"""Offline checks for agent selection in the Agent testers workflow."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def select(**inputs):
    env = {"PATH": os.environ["PATH"], **inputs}
    return subprocess.run([sys.executable, "scripts/plan_agent.py"], cwd=ROOT, env=env,
                          text=True, capture_output=True)


class Plan(unittest.TestCase):
    def selection(self, **inputs):
        result = select(**inputs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_codex_preserves_everything_after_the_first_prefix(self):
        for model in ("Vendor/Gpt-X:preview", "  A=B  ", "id\nagent=claude"):
            with self.subTest(model=model):
                plan = self.selection(MODEL="codex:" + model)
                self.assertEqual(plan["agent"], "codex")
                self.assertEqual(plan["android_agent"], "codex")
                self.assertEqual(json.loads(plan["model_json"]), model)

    def test_claude_default_aliases_and_provider_models(self):
        for inputs, expected in [
            ({}, "sonnet"),
            ({"MODEL": ""}, "sonnet"),
            ({"MODEL": "haiku"}, "haiku"),
            ({"MODEL": "vendor/codex:V2", "LLM_BASE_URL": "https://example.org"}, "vendor/codex:V2"),
        ]:
            with self.subTest(inputs=inputs):
                plan = self.selection(**inputs)
                self.assertEqual(plan["agent"], "claude")
                self.assertEqual(json.loads(plan["model_json"]), expected)

    def rejected(self, message, **inputs):
        result = select(**inputs)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_codex_requires_an_explicit_model_id(self):
        for value in ("codex", "codex:", "codex: \t"):
            with self.subTest(value=value):
                self.rejected("codex:<model-id>", MODEL=value)

    def test_codex_conflicts_name_the_setting_to_change(self):
        for inputs, message in [
            ({"LLM_BASE_URL": "https://example.org"}, "clear llm_base_url"),
            ({"HAS_WEB": "true"}, "set web_personas to none"),
            ({"MAP": "robot+agent"}, "set map to none"),
            ({"MAP": "robot+haiku"}, "set map to none"),
            ({"BRIEF": "briefs/map.md"}, "change brief"),
            ({"BRIEF": "./briefs/repair.md"}, "change brief"),
            ({"BRIEF": "briefs/../briefs/map.md"}, "change brief"),
            ({"REPLAY_TRACES": "traces/demo-app", "REPAIR": "3, public"}, "clear repair"),
        ]:
            with self.subTest(inputs=inputs):
                self.rejected(message, MODEL="codex:mobile", **inputs)

    def test_model_free_android_leaves_the_other_platforms_agent_alone(self):
        for inputs in [
            {"MAP": "robot"},
            {"MAP": "changes"},
            {"MAP": "changes", "REPLAY_TRACES": "traces/demo-app"},
            {"REPLAY_TRACES": "traces/demo-app", "REPAIR": "0, public"},
        ]:
            with self.subTest(inputs=inputs):
                plan = self.selection(MODEL="codex:mobile", **inputs)
                self.assertEqual(plan["android_agent"], "none")
                self.assertEqual(plan["agent"], "codex")
                self.assertEqual(plan["repair"], "")
        self.assertEqual(self.selection(MAP="robot")["android_agent"], "none")

    def test_assisted_replay_still_uses_the_selected_claude_model(self):
        plan = self.selection(MODEL="opus", REPLAY_TRACES="traces/demo-app", REPAIR="3, public")
        self.assertEqual(plan["android_agent"], "claude")
        self.assertEqual(json.loads(plan["model_json"]), "opus")
        self.assertEqual(plan["repair"], "3, public")

    def test_web_still_needs_a_url_and_uses_claude(self):
        self.rejected("web_personas needs web_url", HAS_WEB="true")
        plan = self.selection(HAS_WEB="true", WEB_URL="https://example.org", MAP="robot+haiku")
        self.assertEqual(plan["agent"], "claude")
        self.assertEqual(plan["android_agent"], "claude")

    @unittest.skipUnless((ROOT / "tests/node_modules/@actions/expressions").is_dir(),
                         "optional GitHub Actions test dependencies (see tests/test_workflow.mjs)")
    def test_dispatch_through_build_and_persona_job_conditions(self):
        subprocess.run(["node", "tests/test_workflow.mjs"], cwd=ROOT, check=True)
