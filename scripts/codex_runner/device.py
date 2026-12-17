"""Synchronous mobile MCP tools with the same action checks as the response gate."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from codex_runner import android, ios  # noqa: E402
from codex_runner.reports import record  # noqa: E402

PLATFORMS = {"android": android, "ios": ios}
SCREEN = dict(name="screen", description="Observe the initial screen once.", inputSchema=record())


def tools(platform):
    driver = PLATFORMS[platform]
    coordinate = {"type": "integer", "minimum": 0}
    return [
        SCREEN,
        dict(name="tap", description=f"Tap in {driver.UNIT}.", inputSchema=record(x=coordinate, y=coordinate)),
        dict(name="type", description="Replace the focused field with test text.",
             inputSchema=record(text={"type": "string", "maxLength": 1000})),
        *driver.TOOLS,
    ]


def action_count(calls):
    # The initial screen is free. Each later call is one device action.
    return max(0, calls - 1)


def allowed(platform, name, args, count, size, limit):
    if count == 0:
        return name == "screen" and args == {}
    if action_count(count) >= limit or not isinstance(args, dict):
        return False
    if name == "screen" or not any(t["name"] == name for t in tools(platform)):
        return False
    if name == "scroll":
        return args == {"direction": "down"}
    if name == "type":
        return (args.keys() == {"text"} and isinstance(args["text"], str)
                and len(args["text"]) <= 1000 and "\x00" not in args["text"])
    if name not in ("tap", "swipe"):
        return not args
    keys = ("x", "y") if name == "tap" else ("x1", "y1", "x2", "y2")
    return args.keys() == set(keys) and all(
        type(args[k]) is int and 0 <= args[k] < bound for k, bound in zip(keys, size * 2)
    )


class Device:
    def __init__(self, config):
        os.chdir(config["root"])
        os.environ.update(config["env"])
        self.platform = config["platform"]
        self.folder = Path(config["folder"])
        self.state = Path(config["state"])
        self.limit = config["limit"]
        self.count = 0
        self.size = (0, 0)

    def call(self, name, args):
        if not allowed(self.platform, name, args, self.count, self.size, self.limit):
            return {"isError": True, "content": [{"type": "text", "text": "Denied"}]}
        # This stdio server is synchronous. Any failure here terminates it, so
        # it cannot accept another action without a fresh successful capture.
        if self.count:
            PLATFORMS[self.platform].act(name, args, self.size)
            # Count the interaction even if the follow-up screenshot fails.
            self.state.write_text(json.dumps(dict(actions=self.count)))
        self.count += 1
        number = f"{self.count:02}"
        script = f"scripts/{self.platform}/screen.py"
        # The CLI may only report a closed MCP transport if the capture fails.
        # Keep the underlying diagnostic beside the encrypted evidence.
        stderr = subprocess.PIPE if self.platform == "ios" else None
        try:
            raw = subprocess.check_output([sys.executable, script, self.folder, number, "--json"], stderr=stderr)
        except subprocess.CalledProcessError as error:
            if error.stderr:
                (self.folder / "capture-errors.txt").write_bytes(error.stderr)
            raise
        screen = json.loads(raw)
        w, h = self.size = screen["width"], screen["height"]
        actions = action_count(self.count)
        text = (f"{number}.png | {actions} actions taken | {self.limit - actions} actions left | {w}x{h} "
                + PLATFORMS[self.platform].COORDINATES + "\n" + screen["elements"])
        data = (self.folder / f"{number}.png").read_bytes()
        self.state.write_text(json.dumps(dict(number=self.count, actions=action_count(self.count),
                                              text=text, size=self.size)))
        return {"content": [{"type": "text", "text": text},
                            {"type": "image", "mimeType": "image/png", "data": base64.b64encode(data).decode()}]}


if __name__ == "__main__":
    from codex_runner.mcp import serve
    config = json.loads(Path(sys.argv[1]).read_text())
    serve(tools(config["platform"]), lambda: Device(config).call)
