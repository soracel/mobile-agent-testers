"""Android exploration tools. Both the response gate and MCP server check each request."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
from codex_runner.reports import record  # noqa: E402

PIXEL = {"type": "integer", "minimum": 0}
TOOLS = [
    dict(name="screen", description="Observe the initial screen once.", inputSchema=record()),
    dict(name="tap", description="Tap in real pixels.", inputSchema=record(x=PIXEL, y=PIXEL)),
    dict(name="swipe", description="Swipe between two real pixel positions over 400 ms.",
         inputSchema=record(x1=PIXEL, y1=PIXEL, x2=PIXEL, y2=PIXEL)),
    dict(name="back", description="Press Android Back.", inputSchema=record()),
    dict(name="type", description="Replace the focused field with test text.",
         inputSchema=record(text={"type": "string", "maxLength": 1000})),
]


def action_count(calls):
    # The initial screen is free. Each later call is one device action.
    return max(0, calls - 1)


def allowed(name, args, count, size, limit):
    if count == 0:
        return name == "screen" and args == {}
    if action_count(count) >= limit or not isinstance(args, dict):
        return False
    if name == "back":
        return not args
    if name == "type":
        return (args.keys() == {"text"} and isinstance(args["text"], str)
                and len(args["text"]) <= 1000 and "\x00" not in args["text"])
    if name not in ("tap", "swipe"):
        return False
    keys = ("x", "y") if name == "tap" else ("x1", "y1", "x2", "y2")
    return args.keys() == set(keys) and all(
        type(args[k]) is int and 0 <= args[k] < bound for k, bound in zip(keys, size * 2)
    )


def act(name, args):
    if name == "type":
        subprocess.run([sys.executable, "scripts/android/type.py", args["text"], "--strict"],
                       stdout=subprocess.DEVNULL, check=True)
        return
    if name == "back":
        command = ["keyevent", "KEYCODE_BACK"]
    elif name == "tap":
        command = ["tap", str(args["x"]), str(args["y"])]
    elif name == "swipe":
        command = ["swipe", *(str(args[k]) for k in ("x1", "y1", "x2", "y2")), "400"]
    else:
        raise ValueError("unknown device action")
    subprocess.run(["adb", "shell", "input", *command], stdout=subprocess.DEVNULL, check=True)


def check_replay_files(folder, calls):
    # Back may add a separate keyboard note. Check the order of the actual
    # input commands and saved screens independently of those extra notes.
    expected = ["screen"]
    for call in calls[1:]:
        expected.extend(["type" if call["name"] == "type" else "adb", "screen"])
    notes = (folder / "actions.tsv").read_text(encoding="utf-8").splitlines()
    kinds = [line.split("\t")[1] for line in notes]
    if [kind for kind in kinds if kind != "keyboard"] != expected:
        raise ValueError("missing actions or screen notes")
    for n in range(1, len(calls) + 1):
        if not (folder / f"{n:02}.xml").stat().st_size:
            raise ValueError("missing screen tree")


class Android:
    def __init__(self, config):
        os.chdir(config["root"])
        os.environ.update(config["env"])
        self.folder = Path(config["folder"])
        self.state = Path(config["state"])
        self.limit = config["limit"]
        self.count = 0
        self.size = (0, 0)

    def call(self, name, args):
        if not allowed(name, args, self.count, self.size, self.limit):
            return {"isError": True, "content": [{"type": "text", "text": "Denied"}]}
        # This stdio server is synchronous. Any failure here terminates it, so
        # it cannot accept another action without a fresh successful capture.
        if self.count:
            act(name, args)
        self.count += 1
        number = f"{self.count:02}"
        raw = subprocess.check_output([sys.executable, "scripts/android/screen.py", self.folder, number, "--json"])
        screen = json.loads(raw)
        w, h = self.size = screen["width"], screen["height"]
        text = (f"{number}.png | {self.limit - action_count(self.count)} actions left | {w}x{h} real pixels. "
                "Image half size. Double image coordinates only.\n"
                + screen["elements"])
        data = (self.folder / f"{number}.png").read_bytes()
        self.state.write_text(json.dumps(dict(number=self.count, text=text, size=self.size)))
        return {"content": [{"type": "text", "text": text},
                            {"type": "image", "mimeType": "image/png", "data": base64.b64encode(data).decode()}]}


if __name__ == "__main__":
    from codex_runner.mcp import serve
    serve(TOOLS, lambda: Android(json.loads(Path(sys.argv[1]).read_text())).call)
