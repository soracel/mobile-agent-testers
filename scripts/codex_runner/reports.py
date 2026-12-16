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
    if mission in ("explore", "custom"):
        return record(score=SCORE, issues=issues(screens))
    raise ValueError("unsupported mission")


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
    # Only the runner inserts evidence links into the report.
    text = [result["report"], data.get("note", "")]
    text.extend(item[field] for item in data.get("improvements", []) for field in ("title", "why", "screen"))
    if re.search(r"\.png|[\[\]<>]|(?:screen(?:shot)?|capture)\s*#?\d", "\n".join(text), re.I):
        raise ValueError("inline evidence")
    references = {number for item in items for number in item["screens"]}
    if "reproduced" in data:
        if not data["evidence"]:
            raise ValueError("missing reproduction evidence")
        references.update(data["evidence"])
    return references


def heading_fields(data):
    if "reproduced" in data:
        return {"Reproduced": data["reproduced"]}
    if "goal_reached" in data:
        return {"Goal reached": data["goal_reached"], "Score": f"{data['score']}/10", "Actions": str(data["actions"])}
    return {}


def heading(data):
    lines = [f"{label}: {value}" for label, value in heading_fields(data).items()]
    return "\n".join(lines) + "\n\n" if lines else ""


def report_body(report, data):
    # The model may repeat the brief's headings. Never count them as a narrative.
    fields = {k.lower(): v for k, v in heading_fields(data).items()}
    body = []
    for line in report.splitlines():
        plain = line.strip().strip("#").translate(str.maketrans("", "", "*_`"))
        label, colon, value = plain.partition(":")
        key = label.strip().lower()
        if not colon or key not in fields:
            body.append(line)
            continue
        parts = value.split(maxsplit=1)
        if not parts or parts[0].rstrip(".,").lower() != fields[key]:
            raise ValueError("conflicting report heading")
        if len(parts) > 1:
            body.append(parts[1])
    narrative = "\n".join(body).strip()
    if not narrative:
        raise ValueError("missing report body")
    return narrative


def evidence_lines(data):
    for index, issue in enumerate(data["issues"], 1):
        yield f"- Issue {index} — {links(issue['screens'])}"
    if "reproduced" in data:
        yield f"- {' '.join(data['note'].split())} — {links(data['evidence'])}"
    for index, idea in enumerate(data.get("improvements", []), 1):
        detail = (f"- Improvement {index} ({idea['impact']}, {idea['area']}) — {idea['title']} "
                  f"on {idea['screen']}. {idea['why']}")
        yield " ".join(detail.split()) + " " + links(idea["screens"])


def links(numbers):
    return " ".join(f"[{n}]({n}.png)" for n in dict.fromkeys(numbers))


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
        if not isinstance(data, dict):
            return None
        # Older status records did not specify the mission and allowed a reproduction score.
        legacy = mission is None
        if legacy:
            mission = "reproduce" if "reproduced" in data else "explore"
        expected = findings_schema(mission, SCREENS)
        if legacy and mission == "reproduce" and "score" in data:
            expected = record(**expected["properties"], score=SCORE)
        if not valid(data, expected):
            return None
        captures = set(LINK.findall(report))
        if legacy:
            narrative = re.sub(r"^- Issue [0-9]+ —[ \t]*$", "", LINK.sub("", report), flags=re.M).strip()
            if not narrative or (mission == "explore" and not captures):
                return None
            if mission == "reproduce" and not re.match(rf"Reproduced:\s*{data['reproduced']}\b", narrative, re.I):
                return None
        else:
            body, _, footer = report.rstrip().rpartition("\n\n")
            if not body.startswith(heading(data)) or not footer:
                return None
            lines = footer.splitlines()
            numbers = LINK.findall(lines[0])
            if not numbers or lines != [links(numbers), *evidence_lines(data)]:
                return None
            narrative = report_body(body, data)
        references = check_evidence(dict(report=narrative, findings=data), actions)
        captures.update(references)
        if not all(has_capture(folder, n) for n in captures):
            return None
        return data
    except (OSError, ValueError):
        return None


def write_reports(folder, result):
    """Only previously verified capture numbers become Markdown links."""
    data = result["findings"]
    evidence = [links(result["screens"]), *evidence_lines(data)]
    narrative = report_body(result["report"], data)
    report = heading(data) + narrative + "\n\n" + "\n".join(evidence) + "\n"
    markdown, findings = folder / "report.md", folder / "findings.json"
    try:
        markdown.write_text(report, encoding="utf-8")
        findings.write_text(json.dumps(result["findings"], indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError):
        markdown.unlink(missing_ok=True)
        findings.unlink(missing_ok=True)
        raise
