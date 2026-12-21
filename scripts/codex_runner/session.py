"""Boundary between the pinned CLI's Responses requests and the model."""
from abc import ABC, abstractmethod
import base64
import json
import re

NAMESPACE = "mcp__device"
# These built-ins are still advertised by the pinned CLI. Never forward them.
OMIT = {("namespace", "message_user"), ("function", "list_mcp_resources"),
        ("function", "list_mcp_resource_templates"), ("function", "read_mcp_resource")}


class RestrictionError(ValueError):
    """Only static status labels or HTTP status numbers may reach logs."""


class DeviceError(RestrictionError):
    """A fixed failure code, never a proposed tool name, arguments or screen text."""


def require(valid, reason):
    if not valid:
        raise RestrictionError(reason)


class RestrictedSession(ABC):
    def __init__(self, model, brief, schema, tools):
        self.started = False
        self.model = model
        self.brief = brief
        self.schema = schema
        self.tools = tools
        self.awaiting_response = False
        self.final = ""
        self.calls: list[dict] = []
        self.history: list[dict] = []
        self.images: list[bytes] = []

    def request(self, body):
        """Check the actual catalog and image input before each model request."""
        require(not self.awaiting_response and not self.final, "duplicate request")
        require(body["model"] == self.model, "model")
        tools = [t for t in body["tools"] if (t["type"], t.get("name")) not in OMIT]
        require(len(tools) == 1 and tools[0]["type"] == "namespace"
                and tools[0]["name"] == NAMESPACE, "catalog")
        require(sorted((t["type"], t["name"]) for t in tools[0]["tools"])
                == sorted(("function", name) for name in self.tools), "device tools")
        if self.calls:
            output = body["input"][-1] if body["input"] else {}
            require(output.get("type") == "function_call_output"
                    and output["call_id"] == self.calls[-1]["call_id"], "missing observation")
            parts = output["output"]
            number = len(self.calls)
            elements, image = self.observation(number)
            url = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
            # Drop the CLI's timing prefix and all other metadata.
            if len(parts) == 3 and parts[0].get("type") == "input_text" and re.fullmatch(
                    r"Wall time: [0-9.]+ seconds\nOutput:", parts[0]["text"]):
                parts = parts[1:]
            require([p["type"] for p in parts] == ["input_text", "input_image"], "observation format")
            require(parts[0]["text"] == elements, "visible elements")
            require(parts[1].get("image_url") == url, "PNG delivery")
            self.images.append(image)
            self.history.extend([self.calls[-1], {
                "type": "function_call_output", "call_id": output["call_id"],
                "output": [{"type": "input_text", "text": parts[0]["text"]},
                           {"type": "input_image", "image_url": parts[1]["image_url"]}],
            }])
        self.started = True
        self.awaiting_response = True
        return dict(model=self.model, tools=tools, input=[
            {"type": "message", "role": "user", "content": [{"type": "input_text", "text": self.brief}]}
        ] + self.history)

    def accept(self, items):
        """Buffer each response. No unvalidated call may reach the CLI dispatcher."""
        require(self.awaiting_response and len(items) == 1, "unexpected response")
        item = items[0]
        if item.get("type") == "message":
            require(len(item["content"]) == 1 and item["content"][0]["type"] == "output_text", "final answer")
            text = item["content"][0]["text"]
            self.check_answer(text)
            self.final = text
        else:
            if item.get("type") != "function_call" or item.get("namespace") != NAMESPACE:
                raise DeviceError("device_action")
            try:
                args = json.loads(item["arguments"])
            except (KeyError, TypeError, ValueError):
                raise DeviceError("device_action") from None
            if not self.allowed(item.get("name"), args):
                raise DeviceError("device_action")
            self.calls.append(item)
        self.awaiting_response = False

    @abstractmethod
    def observation(self, number) -> tuple[str, bytes]:
        """Expected text and PNG from the dedicated MCP server."""

    @abstractmethod
    def allowed(self, name, args) -> bool:
        """Check order, arguments and remaining budget before dispatch."""

    @abstractmethod
    def check_answer(self, text):
        """Accept one final result only after the required observations."""

    def verify(self, exit_status, events):
        require(exit_status == 0 and self.final and len(self.images) == len(self.calls), "incomplete session")
        expected = (["thread.started", "turn.started"] + ["item.started", "item.completed"] * len(self.calls)
                    + ["item.completed", "turn.completed"])
        require([e["type"] for e in events] == expected, "terminal events")
        for index, call in enumerate(self.calls):
            for offset, status in enumerate(("in_progress", "completed")):
                item = events[2 + 2 * index + offset]["item"]
                require(item["type"] == "mcp_tool_call" and item["server"] == "device"
                        and item["tool"] == call["name"] and item["status"] == status
                        and item["arguments"] == json.loads(call["arguments"]), "MCP execution")
        message = events[-2]["item"]
        require(message["type"] == "agent_message" and message["text"] == self.final, "CLI result")
        return json.loads(self.final)
