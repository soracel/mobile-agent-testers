"""Offline checks for the restricted Codex proof. No account, network or phone."""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PROOF = Path(__file__).resolve().parents[1] / "scripts" / "codex_proof"
sys.path.insert(0, str(PROOF))
from session import MODEL, Session  # noqa: E402


FIXTURES = Path(__file__).parent / "fixtures/codex"
SCREEN = dict(type="function_call", namespace="mcp__device", name="screen", arguments="{}", call_id="a")
TOOLS = [{"type": "namespace", "name": "mcp__device", "tools": [
    {"type": "function", "name": "screen"}, {"type": "function", "name": "submit"}]}]


def device(*calls, code="0123", env=None):
    requests = [("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "test", "version": "1"}}),
                ("tools/list", {})]
    requests.extend(("tools/call", {"name": name, "arguments": args}) for name, args in calls)
    data = "".join(json.dumps(dict(jsonrpc="2.0", id=i, method=method, params=params)) + "\n"
                   for i, (method, params) in enumerate(requests))
    with tempfile.TemporaryDirectory() as tmp:
        fixture = Path(tmp) / "fixture"
        fixture.write_text(code + " 4567")
        proc = subprocess.run([sys.executable, "-I", "-S", str(PROOF / "device.py"), str(fixture)],
                              input=data, capture_output=True, env=env or {}, text=True, check=True)
    return [json.loads(line) for line in proc.stdout.splitlines()][1:]


class Device(unittest.TestCase):
    def test_server_refuses_to_start_with_credentials(self):
        for key in ["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "PROOF_SESSION", "CODEX_API_KEY"]:
            with self.subTest(key=key):
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    device(("screen", {}), env={key: "private"})
                self.assertNotIn("private", failure.exception.stdout + failure.exception.stderr)

    def test_visual_target_varies_while_elements_stay_the_same(self):
        tools, first = device(("screen", {}))
        self.assertCountEqual([t["name"] for t in tools["result"]["tools"]], ["screen", "submit"])
        images = set()
        for reply in [first, device(("screen", {}), code="9876")[1]]:
            text, image = reply["result"]["content"]
            self.assertIn("01.png", text["text"])
            self.assertEqual(text, first["result"]["content"][0])
            self.assertEqual(image["mimeType"], "image/png")
            data = base64.b64decode(image["data"], validate=True)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            images.add(data)
        self.assertGreater(len(images), 1)

    def test_denies_extra_powers_and_out_of_order_actions(self):
        calls = [
            ("submit", {"code": "1234"}),
            ("screen", {"device": "second"}),
            ("screen", {"path": "../file"}),
            ("shell", {"command": "echo hello"}),
            ("web_search", {}),
            ("read_mcp_resource", {"uri": "file:///private"}),
        ]
        after_screen = [
            ("screen", {}),
            ("submit", {"code": "1234", "device": "second"}),
            ("submit", {"code": 1234}),
            ("submit", {"code": "abcd"}),
            ("submit", {"code": "12345"}),
        ]
        replies = device(*calls, ("screen", {}), *after_screen)[1:]
        self.assertIn("01.png", replies.pop(len(calls))["result"]["content"][0]["text"])
        for call, reply in zip(calls + after_screen, replies):
            with self.subTest(call=call):
                self.assertTrue(reply["result"]["isError"])

    def test_one_attempt_and_a_fresh_numbered_receipt(self):
        submit = ("submit", {"code": "0123"})
        _, first, second, retry = device(("screen", {}), submit, submit)
        receipt = second["result"]["content"]
        self.assertIn("02.png", receipt[0]["text"])
        self.assertNotIn("4567", receipt[0]["text"])
        self.assertNotEqual(first["result"]["content"][1], receipt[1])
        self.assertTrue(retry["result"]["isError"])
        _, _, wrong, retry = device(("screen", {}), ("submit", {"code": "3210"}), submit)
        self.assertTrue(wrong["result"]["isError"])
        self.assertTrue(retry["result"]["isError"])


class PersonaRun(unittest.TestCase):
    def test_unverified_cli_cannot_start_or_leak_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            cli = Path(tmp) / "codex"
            cli.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo codex-cli 0.177.2; '
                           'echo private >&2; else touch mission; fi\n')
            cli.chmod(0o700)
            result = subprocess.run([sys.executable, str(PROOF / "run.py")], cwd=tmp,
                                    env={"PATH": tmp + ":/usr/bin:/bin", "HOME": tmp},
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("0.177.1", result.stdout)
            self.assertNotIn("private", result.stdout + result.stderr)
            self.assertFalse((Path(tmp) / "mission").exists())

    def test_only_device_tools_reach_the_model_and_return_to_codex(self):
        session = Session("0123", "4567")
        request = dict(model=MODEL, input=[], tools=TOOLS)
        for bad in [[], TOOLS + [{"type": "function", "name": "exec_command"}],
                    TOOLS + [{"type": "web_search"}],
                    [{"type": "namespace", "name": "mcp__device", "tools": []}]]:
            with self.assertRaises(ValueError):
                session.request(dict(request, tools=bad))
        request["tools"] = TOOLS + [{"type": "function", "name": "read_mcp_resource"}]
        self.assertEqual(session.request(request)["tools"], TOOLS)
        for bad_call in [dict(SCREEN, name="exec_command"), dict(SCREEN, namespace="mcp__other"),
                         dict(SCREEN, arguments='{"path":"file"}'), dict(SCREEN, name="read_mcp_resource"),
                         dict(SCREEN, arguments='{"device":"another"}'), {"type": "web_search_call"}]:
            with self.assertRaises(ValueError):
                session.accept([bad_call])
        session.accept([SCREEN])
        with self.assertRaises(ValueError):
            session.request(request)  # no screenshot

    def test_replay_complete_persona_run_and_reject_invalid_results(self):
        sample = json.loads((FIXTURES / "complete.json").read_text())
        _, first, second = device(("screen", {}), ("submit", {"code": "0123"}))
        session = Session("0123", "4567")
        session.request(dict(model=MODEL, tools=TOOLS, input=[]))
        for name, args, reply in [("screen", {}, first), ("submit", {"code": "0123"}, second)]:
            session.accept([dict(type="function_call", namespace="mcp__device", name=name,
                                 arguments=json.dumps(args), call_id=name)])
            text, image = reply["result"]["content"]
            output = [{"type": "input_text", "text": text["text"]},
                      {"type": "input_image", "image_url": "data:image/png;base64," + image["data"]}]
            observation = dict(type="function_call_output", call_id=name, output=output)
            session.request(dict(model=MODEL, tools=TOOLS, input=[observation]))
        events = sample["events"]
        message = events[-2]["item"]["text"]
        result = json.loads(message)
        issue = dict(title="Problem", severity="minor", screen="Code", screens=["../01"])
        changes: list[dict] = [
            dict(report=" "), dict(report="See [bad](03.png)"), dict(receipt="1234"),
            dict(report="See [missing][ref]\n\n[ref]: file:///tmp/03.jpg"),
            dict(screens=["01", "03"]), dict(path="../report.md"),
            dict(findings={"score": True, "issues": []}), dict(findings={"score": 11, "issues": []}),
            dict(findings={"score": 8, "issues": [issue]}),
            dict(findings={"score": 8, "issues": [dict(issue, screens=["02"], severity="urgent")]}),
        ]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(ValueError):
                session.accept([dict(type="message", content=[dict(type="output_text",
                                     text=json.dumps(dict(result, **change)))])])
        session.accept([dict(type="message", content=[dict(type="output_text", text=message)])])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "results/alex"
            unauthorized = {"type": "item.started", "item": {"type": "command_execution"}}
            failed = json.loads((FIXTURES / "refused.json").read_text())
            for status, stream in [(failed["exit_status"], failed["events"]),
                                   (1, events), (0, events[:-1]), (0, events + events),
                                   (0, events[:2] + [unauthorized] + events[2:])]:
                with self.assertRaises(ValueError):
                    session.finish(status, stream, folder)
                self.assertFalse(folder.exists())
            session.finish(sample["exit_status"], events, folder)
            self.assertIn(result["report"], (folder / "report.md").read_text())
            self.assertEqual(json.loads((folder / "findings.json").read_text()), result["findings"])
            self.assertNotEqual((folder / "01.png").read_bytes(), (folder / "02.png").read_bytes())

    def test_cannot_skip_an_observation_or_pass_off_a_text_result_as_an_image(self):
        session = Session("0123", "4567")
        request = dict(model=MODEL, input=[], tools=TOOLS)
        session.request(request)
        session.accept([SCREEN])
        with self.assertRaises(ValueError):
            session.accept([dict(SCREEN, name="submit", arguments='{"code":"0123"}')])
        for output in [[{"type": "input_text", "text": "01.png | Code"}],
                       [{"type": "input_text", "text": "01.png | Code"},
                        {"type": "input_image", "image_url": "data:image/png;base64,AAAA"}]]:
            with self.assertRaises(ValueError):
                session.request(dict(request, input=[dict(type="function_call_output", call_id="a", output=output)]))

    def test_rejects_answer_in_text_or_extra_image(self):
        _, reply = device(("screen", {}))
        text, image = reply["result"]["content"]
        elements = {"type": "input_text", "text": text["text"]}
        picture = {"type": "input_image", "image_url": "data:image/png;base64," + image["data"]}
        leak = {"type": "input_text", "text": "01.png | Code 0123"}
        for output in [[leak, picture], [elements, picture, leak], [elements, picture, picture]]:
            session = Session("0123", "4567")
            session.request(dict(model=MODEL, tools=TOOLS, input=[]))
            session.accept([SCREEN])
            observation = dict(type="function_call_output", call_id="a", output=output)
            with self.assertRaises(ValueError):
                session.request(dict(model=MODEL, tools=TOOLS, input=[observation]))

    def test_refuses_a_second_model_request_without_a_device_response(self):
        session = Session("0123", "4567")
        request = dict(model=MODEL, input=[], tools=TOOLS)
        session.request(request)
        with self.assertRaises(ValueError):
            session.request(request)
