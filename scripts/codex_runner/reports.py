"""Standard exploration findings and evidence references."""
import json
import re
import zlib


def record(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


TEXT = {"type": "string"}
SEVERITY = {"type": "string", "enum": ["blocker", "major", "minor", "cosmetic"]}
SCREENS = {"type": "array", "items": TEXT}
SCORE = {"type": "integer"}
LINK = re.compile(r"\[([0-9]{2,})\]\(\1\.png\)")


def issues(screens):
    issue = record(title=TEXT, screen=TEXT, screens=screens, severity=SEVERITY)
    return {"type": "array", "items": issue}


def schema(screens, **extra):
    findings = record(score=SCORE, issues=issues(screens))
    return record(report=TEXT, screens=screens, findings=findings, **extra)


def valid(value, schema):
    kind = schema["type"]
    if kind == "object":
        return (isinstance(value, dict) and value.keys() == schema["properties"].keys()
                and all(valid(v, schema["properties"][k]) for k, v in value.items()))
    if kind == "array":
        return isinstance(value, list) and all(valid(v, schema["items"]) for v in value)
    if kind == "integer":
        return type(value) is int and 0 <= value <= 10
    return (isinstance(value, str) and bool(value.strip())
            and ("enum" not in schema or value in schema["enum"]))


def check_evidence(result):
    if any(not issue["screens"] for issue in result["findings"]["issues"]):
        raise ValueError("missing evidence")
    # Evidence links belong to the runner. The narrative is plain text.
    if re.search(r"\.png|[\[\]<>]|(?:screen(?:shot)?|capture)\s*#?\d", result["report"], re.I):
        raise ValueError("inline evidence")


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


def read_findings(folder):
    """Check that a collected result still has its report and the evidence it cites."""
    try:
        report = (folder / "report.md").read_text(encoding="utf-8")
        data = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
        narrative = re.sub(r"^- Issue [0-9]+ —[ \t]*$", "", LINK.sub("", report), flags=re.M).strip()
        if not narrative or not isinstance(data, dict):
            return None
        fields = dict(issues=issues(SCREENS))
        if "reproduced" not in data or "score" in data:
            fields["score"] = SCORE
        if "reproduced" in data:
            fields.update(reproduced=dict(type="string", enum=["yes", "no", "unclear"]), note=TEXT, evidence=SCREENS)
        if not valid(data, record(**fields)):
            return None
        if "reproduced" in data:
            verdict = re.match(r"Reproduced:\s*(yes|no|unclear)\b", narrative, re.I)
            if not verdict or verdict[1].lower() != data["reproduced"]:
                return None
        check_evidence(dict(report=narrative, findings=data))
        captures = set(LINK.findall(report))
        if not data.get("evidence", captures):
            return None
        captures.update(data.get("evidence", []))
        for issue in data["issues"]:
            captures.update(issue["screens"])
        if not all(has_capture(folder, n) for n in captures):
            return None
        return data
    except (OSError, ValueError):
        return None


def write_reports(folder, result):
    """Only previously verified capture numbers become Markdown links."""
    def links(numbers):
        return " ".join(f"[{n}]({n}.png)" for n in dict.fromkeys(numbers))

    evidence = [links(result["screens"])]
    for index, issue in enumerate(result["findings"]["issues"], 1):
        evidence.append(f"- Issue {index} — {links(issue['screens'])}")
    report = result["report"] + "\n\n" + "\n".join(evidence) + "\n"
    markdown, findings = folder / "report.md", folder / "findings.json"
    try:
        markdown.write_text(report, encoding="utf-8")
        findings.write_text(json.dumps(result["findings"], indent=2) + "\n", encoding="utf-8")
    except (OSError, UnicodeError):
        markdown.unlink(missing_ok=True)
        findings.unlink(missing_ok=True)
        raise
