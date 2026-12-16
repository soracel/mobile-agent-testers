"""Structured mobile findings and runner-owned evidence references."""
import json
import re
import zlib


def record(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


TEXT = {"type": "string"}
SEVERITY = {"type": "string", "enum": ["blocker", "major", "minor", "cosmetic"]}
SCREENS = {"type": "array", "items": TEXT}
SCORE = {"type": "integer", "minimum": 0, "maximum": 10}
AREAS = ("onboarding", "navigation", "copy", "layout", "feedback", "trust", "performance",
         "feature", "accessibility", "translation")
IMPACTS = ("high", "medium", "low")
GOALS = ("yes", "partly", "no")
RESULTS = ("yes", "unclear", "no")
LINK = re.compile(r"\[([0-9]{2,})\]\(\1\.png\)")


def issues(screens):
    issue = record(title=TEXT, screen=TEXT, screens=screens, severity=SEVERITY)
    return {"type": "array", "items": issue}


def findings_schema(mission, screens):
    if mission == "reproduce":
        return record(reproduced=dict(type="string", enum=RESULTS), note=TEXT, evidence=screens,
                      issues=issues(screens))
    if mission == "improve":
        improvement = record(title=TEXT, screen=TEXT, screens=screens, why=TEXT,
                             area=dict(type="string", enum=AREAS), impact=dict(type="string", enum=IMPACTS))
        return record(score=SCORE, issues=issues(screens), goal_reached=dict(type="string", enum=GOALS),
                      actions=dict(type="integer", minimum=0),
                      improvements=dict(type="array", items=improvement, maxItems=7))
    return record(score=SCORE, issues=issues(screens))


def schema(screens, mission="explore", **extra):
    return record(report=TEXT, screens=screens, findings=findings_schema(mission, screens), **extra)


def valid(value, schema):
    kind = schema["type"]
    if kind == "object":
        return (isinstance(value, dict) and value.keys() == schema["properties"].keys()
                and all(valid(v, schema["properties"][k]) for k, v in value.items()))
    if kind == "array":
        return (isinstance(value, list) and len(value) <= schema.get("maxItems", len(value))
                and all(valid(v, schema["items"]) for v in value))
    if kind == "integer":
        return type(value) is int and schema["minimum"] <= value <= schema.get("maximum", value)
    return (isinstance(value, str) and bool(value.strip())
            and ("enum" not in schema or value in schema["enum"]))


def check_evidence(result, actions=None):
    data = result["findings"]
    if "actions" in data and data["actions"] != actions:
        raise ValueError("incorrect device action count")
    items = data["issues"] + data.get("improvements", [])
    if any(not item["screens"] for item in items):
        raise ValueError("missing evidence")
    # Evidence links belong to the runner. The narrative is plain text.
    if re.search(r"\.png|[\[\]<>]|(?:screen(?:shot)?|capture)\s*#?\d", result["report"], re.I):
        raise ValueError("inline evidence")
    references = {number for item in items for number in item["screens"]}
    if "reproduced" in data:
        verdicts = re.findall(r"^\s*Reproduced:\s*(\w+)", result["report"], re.I | re.M)
        if any(v.lower() != data["reproduced"] for v in verdicts):
            raise ValueError("conflicting verdict")
        if not data["evidence"]:
            raise ValueError("missing reproduction evidence")
        references.update(data["evidence"])
    return references


def heading(data):
    if "reproduced" in data:
        return f"Reproduced: {data['reproduced']}\n\n"
    if "goal_reached" in data:
        return f"Goal reached: {data['goal_reached']}\nScore: {data['score']}/10\nActions: {data['actions']}\n\n"
    return ""


def has_capture(folder, number):
    if not re.fullmatch(r"[0-9]{2,}", number):
        return False
    # Collection runs without Pillow. Verify PNG chunks without decompressing
    # image data from the downloaded archive.
    image = memoryview((folder / f"{number}.png").read_bytes())
    if image[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        return False
    pos, has_pixels = 8, False
    while pos + 12 <= len(image):
        size = int.from_bytes(image[pos:pos + 4], "big")
        kind = image[pos + 4:pos + 8]
        end = pos + 8 + size
        if end + 4 > len(image) or zlib.crc32(image[pos + 4:end]) != int.from_bytes(image[end:end + 4], "big"):
            return False
        if kind == b"IDAT" and size:
            has_pixels = True
        if kind == b"IEND":
            return has_pixels and size == 0 and end + 4 == len(image)
        pos = end + 4
    return False


def read_findings(folder, mission=None, actions=None):
    """Check that a collected result still has its report and the evidence it cites."""
    try:
        report = (folder / "report.md").read_text(encoding="utf-8")
        data = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
        narrative = re.sub(r"^- (?:Issue|Improvement) [0-9]+ —[ \t]*$", "", LINK.sub("", report), flags=re.M).strip()
        if not narrative or not isinstance(data, dict):
            return None
        # Older status records did not specify the mission and allowed a reproduction score.
        expected = findings_schema(mission, SCREENS)
        if mission is None and "reproduced" in data:
            expected = findings_schema("reproduce", SCREENS)
            if "score" in data:
                expected = record(**expected["properties"], score=SCORE)
        if not valid(data, expected):
            return None
        if mission == "improve" and not narrative.startswith(heading(data)):
            return None
        if "reproduced" in data:
            verdict = re.match(r"Reproduced:\s*(yes|no|unclear)\b", narrative, re.I)
            if not verdict or verdict[1].lower() != data["reproduced"]:
                return None
        references = check_evidence(dict(report=narrative, findings=data), actions)
        captures = set(LINK.findall(report))
        if not captures and (mission or "reproduced" not in data):
            return None
        captures.update(references)
        if not all(has_capture(folder, n) for n in captures):
            return None
        return data
    except (OSError, ValueError):
        return None


def write_reports(folder, result):
    """Only previously verified capture numbers become Markdown links."""
    def links(numbers):
        return " ".join(f"[{n}]({n}.png)" for n in dict.fromkeys(numbers))

    data = result["findings"]
    evidence = [links(result["screens"] + data.get("evidence", []))]
    for label, items in (("Issue", data["issues"]), ("Improvement", data.get("improvements", []))):
        for index, item in enumerate(items, 1):
            evidence.append(f"- {label} {index} — {links(item['screens'])}")
    prefix = heading(data)
    narrative = result["report"].strip().removeprefix(prefix.strip()).strip()
    report = prefix + narrative + "\n\n" + "\n".join(evidence) + "\n"
    markdown, findings = folder / "report.md", folder / "findings.json"
    try:
        markdown.write_text(report, encoding="utf-8")
        findings.write_text(json.dumps(result["findings"], indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError):
        markdown.unlink(missing_ok=True)
        findings.unlink(missing_ok=True)
        raise
