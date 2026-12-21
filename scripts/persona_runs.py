"""Read a persona run once, keeping agent process status separate from the evidence."""
import json
import os
import re
import stat
import struct
import sys
import zlib
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

import agent_status

ORDER = {"blocker": 0, "major": 1, "minor": 2, "cosmetic": 3}
STANDARD = ("AGENT_BRIEF.md", "briefs/aegis.md", "briefs/ankidroid.md")
REPRODUCE = "briefs/reproduce.md"
IMPROVE = "briefs/improve.md"
RESULTS = ("yes", "unclear", "no")
GOALS = ("yes", "partly", "no")
IMPACTS = ("high", "medium", "low")
AREAS = ("onboarding", "navigation", "copy", "layout", "feedback", "trust", "performance",
         "feature", "accessibility", "translation")


class Outcome(Enum):
    COMPLETED = "completed"
    ZERO_FINDINGS = "completed with zero findings"
    INCOMPLETE = "incomplete"
    UNVERIFIED = "unverified"


@dataclass
class PersonaRun:
    persona: str
    process: str
    outcome: Outcome
    reason: str = ""
    data: Optional[dict] = None


def regular_under(root, path):
    """Resolved path to a regular file under root with no symlink components inside root, or None."""
    try:
        rel = path.relative_to(root)
        cur = root
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                return None
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        root_resolved = root.resolve()
        resolved = path.resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    return resolved if root_resolved in resolved.parents else None


def read_text(root, path):
    target = regular_under(root, path)
    try:
        if target and target.stat().st_size <= 5 * 1024 * 1024:
            return target.read_text(encoding="utf-8").strip()
        return ""
    except (OSError, UnicodeError):
        return ""


def read_object(root, path):
    try:
        data = json.loads(read_text(root, path))
        # JSON escapes can contain lone surrogates that break UTF-8 output for the whole run.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def field(item, key):
    value = item.get(key)
    return value.strip().lower() if isinstance(value, str) else ""


def valid_references(value):
    return isinstance(value, list) and bool(value) and all(isinstance(s, str) and s.strip() for s in value)


def valid_item(item):
    return (isinstance(item, dict) and field(item, "title") and field(item, "screen")
            and valid_references(item.get("screens")))


def valid_png(path):
    """Check the non-interlaced PNGs written by the screen tools without requiring Pillow."""
    if not path:
        return False
    try:
        # Bound both the file and the inflated scanlines of an untrusted capture.
        limit = 128 * 1024 * 1024
        if path.stat().st_size > limit:
            return False
        image = memoryview(path.read_bytes())
        if image[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
            return False
        width, height, depth, color, compression, filtering, interlace = struct.unpack_from(">IIBBBBB", image, 16)
        channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
        if not width or not height or not channels or compression or filtering or interlace:
            return False
        if depth not in (1, 2, 4, 8, 16) or (depth < 8 and channels > 1) or (color == 3 and depth > 8):
            return False
        stride = 1 + (width * depth * channels + 7) // 8
        expected = stride * height
        if expected > limit:
            return False
        pos, pixels = 8, bytearray()
        palette = False
        previous = None
        while pos + 12 <= len(image):
            size, kind = struct.unpack_from(">I4s", image, pos)
            end = pos + 8 + size
            if end + 4 > len(image) or zlib.crc32(image[pos + 4:end]) != struct.unpack_from(">I", image, end)[0]:
                return False
            if kind == b"IDAT":
                if (color == 3 and not palette) or (pixels and previous != b"IDAT"):
                    return False
                pixels.extend(image[pos + 8:end])
            elif kind == b"PLTE":
                if palette or pixels or color in (0, 4) or not 0 < size <= 768 or size % 3:
                    return False
                palette = True
            elif kind == b"IEND":
                if size or end + 4 != len(image):
                    return False
                stream = zlib.decompressobj()
                rows = stream.decompress(pixels, expected + 1)
                return (stream.eof and not stream.unused_data and len(rows) == expected
                        and all(f <= 4 for f in rows[::stride]))
            elif pos != 8 and kind[:1].isupper():  # unknown critical chunk or duplicate header
                return False
            previous = kind
            pos = end + 4
    except (OSError, struct.error, zlib.error):
        return False
    return False


def screenshots_match(root, folder, references, report, actions):
    # Compare references with known names. Never open a path supplied by the agent.
    captures = [p for p in folder.glob("*.png") if re.fullmatch("[0-9]+", p.stem)]
    if not captures or len(captures) < actions:
        return False
    names: set[str] = set()
    for p in captures:
        names.update((p.stem, p.name, f"./{p.name}", f"results/{folder.name}/{p.name}"))
    for token in re.findall(r"""[^\s\[\]()<>*'"`|,]+""", report):
        path = re.match(r".+\.png\b", token, re.I)
        if path:
            references.add(path[0])
    references.update(re.findall(r"!\[[^\[\]\n]*\]\(([^)]*)\)", report))
    plain = report.translate(str.maketrans("", "", "*_`[]"))
    for numbers in re.findall(r"\b(?:screenshots?|screens?|captures?)\s*:?\s*#?"
                              r"([0-9]+(?:\s*(?:,|and|&|[-–])\s*#?[0-9]+)*)", plain, re.I):
        cited = set(re.findall("[0-9]+", numbers))
        for start, end in re.findall(r"([0-9]+)\s*[-–]\s*#?([0-9]+)", numbers):
            if max(len(start), len(end)) > 9 or not 0 <= int(end) - int(start) < len(captures):
                return False
            cited.update(str(i).zfill(len(start)) for i in range(int(start) + 1, int(end)))
        references.update(n if n in names else n.zfill(2) for n in cited)
    for label, target in re.findall(r"\[([0-9]+)\]\(([^)]*)\)", report):
        if target not in names or target.split("/")[-1] != f"{label}.png":
            return False
    return references <= names and all(valid_png(regular_under(root, p)) for p in captures)


def heading_matches(plain, label, answer):
    values = re.findall(rf"^\s*{label}:\s*(\w+)", plain, re.M)
    return plain.startswith(label + ":") and set(values) == {answer}


def check_evidence(root, folder, data, brief):
    report = read_text(root, folder / "report.md")
    if not re.sub(r"!?\[[^\[\]]*\]\([^)]*\)", "", report).strip() or "\0" in report:
        return "Missing or unreadable report"
    if not data or not isinstance(data.get("issues"), list):
        return "Missing or invalid findings"
    score = data.get("score")
    if (brief != REPRODUCE or "score" in data) and (type(score) not in (int, float) or not 0 <= score <= 10):
        return "Missing or invalid findings score"
    references = set()
    notes = [report]
    for issue in data["issues"]:
        if not valid_item(issue) or field(issue, "severity") not in ORDER:
            return "Invalid issue in findings"
        references.update(issue["screens"])
        notes.extend((issue["title"], issue["screen"]))
    plain = report.translate(str.maketrans("", "", "#*_`")).strip().lower()
    if brief == REPRODUCE:
        answer = field(data, "reproduced")
        if answer not in RESULTS or not field(data, "note") or not valid_references(data.get("evidence")):
            return "Missing or invalid reproduction verdict, note or evidence"
        if not heading_matches(plain, "reproduced", answer):
            return "Missing or inconsistent reproduction verdict in report"
        references.update(data["evidence"])
        notes.append(data["note"])
    elif "reproduced" in data:
        return "Unexpected reproduction verdict for this brief"
    actions = 0
    if brief == IMPROVE:
        goal, actions, ideas = field(data, "goal_reached"), data.get("actions"), data.get("improvements")
        if (goal not in GOALS or type(actions) is not int or not 0 <= actions <= sys.maxsize
                or not isinstance(ideas, list) or len(ideas) > 7):
            return "Missing or invalid walkthrough findings"
        rating = re.search(r"\bscore:\s*(\d+(?:\.\d+)?)\s*/\s*10\b", plain)
        if not heading_matches(plain, "goal reached", goal) or not rating or float(rating[1]) != score:
            return "Missing or inconsistent goal or score in report"
        for idea in ideas:
            if (not valid_item(idea) or not field(idea, "why") or field(idea, "area") not in AREAS
                    or field(idea, "impact") not in IMPACTS):
                return "Invalid improvement in findings"
            references.update(idea["screens"])
            notes.extend((idea["title"], idea["screen"], idea["why"]))
    elif "improvements" in data or "goal_reached" in data:
        return "Unexpected walkthrough findings for this brief"
    if not screenshots_match(root, folder, references, "\n".join(notes), actions):
        return "Missing or invalid screenshot"
    return ""


def read_runs(run_dir):
    root = Path(run_dir)
    for results in sorted(root.glob("*/results")):
        if results.parent.is_symlink() or results.is_symlink() or not results.is_dir():
            continue
        persona = results.parent.name
        output = regular_under(root, results / "agent-output.json")
        errors = regular_under(root, results / "agent-errors.txt")
        status, _ = agent_status.classify(output or os.devnull, errors or os.devnull)
        process = agent_status.describe(status, {}) if output or errors else "unknown"
        marker = results / "mission.json"
        if not marker.exists() and not marker.is_symlink():
            for folder in sorted(results.glob("*")):
                if not folder.is_symlink() and folder.is_dir():
                    replay = regular_under(root, folder / "replays.json")
                    yield PersonaRun(folder.name, process, Outcome.UNVERIFIED, "Replay" if replay else "Brief unknown",
                                     read_object(root, folder / "findings.json"))
            continue

        mission = read_object(root, marker)
        if not mission or type(mission.get("exit_code")) is not int or not 0 <= mission["exit_code"] <= 255:
            yield PersonaRun(persona, process, Outcome.INCOMPLETE, "Invalid mission record")
            continue
        process += f" (exit {mission['exit_code']})"
        if mission.get("persona") != persona:
            yield PersonaRun(persona, process, Outcome.INCOMPLETE, "Persona mismatch")
            continue
        if mission["exit_code"] or status != "finished":
            yield PersonaRun(persona, process, Outcome.INCOMPLETE, "Agent did not finish successfully")
            continue
        folder = results / persona
        data = read_object(root, folder / "findings.json")
        brief = mission.get("brief")
        if brief not in (*STANDARD, REPRODUCE, IMPROVE):
            yield PersonaRun(persona, process, Outcome.UNVERIFIED, "Brief requirements unknown", data)
            continue
        problem = check_evidence(root, folder, data, brief)
        if problem:
            yield PersonaRun(persona, process, Outcome.INCOMPLETE, problem)
        else:
            empty = (not data["issues"] and not data.get("improvements")
                     and (brief != REPRODUCE or field(data, "reproduced") == "no"))
            outcome = Outcome.ZERO_FINDINGS if empty else Outcome.COMPLETED
            yield PersonaRun(persona, process, outcome, data=data)
