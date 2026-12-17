"""iOS Simulator actions in points."""
import os
import subprocess
import sys

from .reports import record

LABEL = "iOS"
ENV = ("UDID", "APP_ID", "DEVELOPER_DIR")
UNIT = "points"
COORDINATES = f"{UNIT}. Image positions and element centres are tap coordinates."
GUIDANCE = """Use simulator points directly for both image positions and element centres.
Tap a field before typing. If iOS asks to paste from CoreSimulatorBridge, tap Allow Paste.
The typing tool triggers that alert."""
TOOLS = [
    dict(name="scroll", description="Scroll down.",
         inputSchema=record(direction={"type": "string", "enum": ["down"]})),
    dict(name="back", description="Swipe from the left edge.", inputSchema=record()),
    dict(name="dismiss_sheet", description="Swipe down to dismiss a sheet.", inputSchema=record()),
    dict(name="enter", description="Press Return.", inputSchema=record()),
    dict(name="relaunch", description="Restart the assigned app.", inputSchema=record()),
]


def act(name, args, size):
    if name == "type":
        subprocess.run([sys.executable, "scripts/ios/type.py", "--stdin", "--strict"],
                       input=args["text"].encode(), stdout=subprocess.DEVNULL, check=True)
        return
    gesture = "dismiss-sheet" if name == "dismiss_sheet" else name
    command = ["bash", "scripts/ios/gesture.sh", gesture]
    if name == "tap":
        command.extend([str(args["x"]), str(args["y"])])
    elif name == "scroll":
        command.append(args["direction"])
    # Bind size-dependent gestures to the last delivered screen on this simulator.
    env = dict(os.environ, SCREEN_WIDTH_POINTS=str(size[0]), SCREEN_HEIGHT_POINTS=str(size[1]))
    subprocess.run(command, env=env, stdout=subprocess.DEVNULL, check=True)
