"""Single-run, loopback-only Responses transport for the proof."""
from http.client import HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
from typing import Optional

from result import SCHEMA
from session import require


def complete(request, headers):
    # Codex supplies the ChatGPT login. Never read auth.json, follow redirects,
    # use an environment-provided endpoint or pass credentials to device.py.
    require(headers.get("Authorization", "").startswith("Bearer "), "authentication")
    auth = {k: headers[k] for k in ("Authorization", "ChatGPT-Account-Id", "User-Agent", "originator")
            if k in headers}
    request.update(instructions="You are a mobile QA tester. Use only the assigned device.",
                   stream=True, store=False, parallel_tool_calls=False, tool_choice="auto",
                   text={"format": {"type": "json_schema", "name": "result", "strict": True, "schema": SCHEMA}})
    connection = HTTPSConnection("chatgpt.com", timeout=45)
    try:
        connection.request("POST", "/backend-api/codex/responses", json.dumps(request),
                           {**auth, "Content-Type": "application/json", "Accept": "text/event-stream"})
        response = connection.getresponse()
        require(response.status == 200, f"model HTTP {response.status}")
        items = []
        for line in response:
            if not line.startswith(b"data: "):
                continue
            event = json.loads(line[6:])
            if event["type"] == "response.output_item.done" and event["item"]["type"] != "reasoning":
                items.append(event["item"])
            if event["type"] == "response.completed":
                return items, event["response"]
        raise ValueError("incomplete stream")
    finally:
        connection.close()


def gate(session, token):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *args):
            pass  # No URLs, headers, or model data in logs.

        def do_POST(self):
            if not secrets.compare_digest(token, self.headers.get("X-Proof-Session", "")):
                self.send_error(403)
                return
            try:
                require(self.path == "/responses" and not server.failure, "endpoint")
                length = int(self.headers["Content-Length"])
                require(0 < length <= 2_000_000, "request size")
                request = session.request(json.loads(self.rfile.read(length)))
                items, response = complete(request, self.headers)
                session.accept(items)
                # Emit only the checked item. Never relay unvalidated stream deltas.
                events = [
                    dict(type="response.created", response={"id": response["id"]}),
                    dict(type="response.output_item.done", item=items[0]),
                    dict(type="response.completed", response={"id": response["id"], "usage": response["usage"]}),
                ]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in events:
                    self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            except Exception as error:
                server.failure = error
                self.send_error(400)

    server = Gate(("127.0.0.1", 0), Handler)
    return server


class Gate(HTTPServer):
    failure: Optional[Exception] = None

    def handle_error(self, request, client_address):
        self.failure = ValueError("connection")
