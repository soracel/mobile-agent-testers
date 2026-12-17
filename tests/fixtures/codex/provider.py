"""Installed as sitecustomize in the test workspace. Replace outbound HTTPS only."""
import http.client
import json
from pathlib import Path


class Responses:
    status = 200

    def __init__(self, host, **kwargs):
        self.host = host

    def request(self, method, path, data, headers):
        if self.host == "chatgpt.com":
            assert headers["Authorization"] == "Bearer private-saved-login"
            assert path == "/backend-api/codex/responses"
        else:
            assert self.host == "api.openai.com"
            assert headers["Authorization"] == "Bearer private-key"
            assert path == "/v1/responses"
        with (Path.home() / "requests.jsonl").open("a") as log:
            print(data, file=log)
        plan = json.loads((Path.home() / "plan.json").read_text())
        index = sum(item["type"] == "function_call_output" for item in json.loads(data)["input"])
        failure = plan["provider_error"]
        if failure and (index or failure.get("before_screen")):
            self.status = failure["status"]
            self.error = {"code": failure["code"], "message": failure.get("message", "private request for 401 tokens")}
            return
        if index < len(plan["calls"]):
            name, args = plan["calls"][index]
            self.item = dict(type="function_call", name=name, arguments=json.dumps(args),
                             namespace="mcp__device", call_id=f"call_{index}")
        else:
            self.item = dict(type="message", role="assistant",
                             content=[dict(type="output_text", text=json.dumps(plan["answer"]))])

    def getresponse(self):
        return self

    def read(self):
        return json.dumps({"error": self.error}).encode()

    def __iter__(self):
        if hasattr(self, "error"):
            yield b'data: ' + json.dumps(dict(type="response.failed", response=dict(error=self.error))).encode() + b'\n'
            return
        for event in [dict(type="response.output_item.done", item=self.item),
                      dict(type="response.completed", response=dict(id="abc", usage=dict(input_tokens=12, output_tokens=8, total_tokens=20)))]:
            yield b"data: " + json.dumps(event).encode() + b"\n"

    def close(self):
        pass


http.client.HTTPSConnection = Responses
