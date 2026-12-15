"""Standard exploration findings and evidence references."""
import json
import re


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
    # Collection also runs without Pillow. Check the PNG header and final chunk
    # so a placeholder or truncated capture cannot stand in for the screenshot.
    with (folder / f"{number}.png").open("rb") as image:
        if image.read(16) != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
            return False
        image.seek(-12, 2)
        return image.read() == b"\x00\x00\x00\x00IEND\xaeB\x60\x82"


def read_findings(folder):
    """Check that a collected result still has its report and the evidence it cites."""
    try:
        report = (folder / "report.md").read_text(encoding="utf-8")
        data = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
        narrative = LINK.sub("", report).strip()
        if not narrative or not isinstance(data, dict):
            return None
        fields = dict(issues=issues(SCREENS))
        if "reproduced" not in data or "score" in data:
            fields["score"] = SCORE
        if "reproduced" in data:
            fields.update(reproduced=dict(type="string", enum=["yes", "no", "unclear"]), note=TEXT, evidence=SCREENS)
        if not valid(data, record(**fields)):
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
