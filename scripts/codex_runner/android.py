"""Android actions in real pixels and evidence for replay."""
import subprocess
import sys

from .reports import record

LABEL = "Android"
ENV = ("ANDROID_SERIAL", "ECR_REAL_ADB", "ECR_ACTION_LOG", "ECR_AVD_NAME")
UNIT = "real pixels"
COORDINATES = f"{UNIT}. Image half size. Double image coordinates only."
GUIDANCE = "Element centres are real pixels. Double coordinates read from the half-size PNG."
PIXEL = {"type": "integer", "minimum": 0}
TOOLS = [
    dict(name="swipe", description="Swipe between two real pixel positions over 400 ms.",
         inputSchema=record(x1=PIXEL, y1=PIXEL, x2=PIXEL, y2=PIXEL)),
    dict(name="back", description="Press Android Back.", inputSchema=record()),
]


def act(name, args, size):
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
