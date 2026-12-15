"""Standard exploration findings and evidence references."""
import json
import re


def record(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


TEXT = {"type": "string"}
SEVERITY = {"type": "string", "enum": ["blocker", "major", "minor", "cosmetic"]}


def schema(screens, **extra):
    issue = record(title=TEXT, screen=TEXT, screens=screens, severity=SEVERITY)
    findings = record(score={"type": "integer"}, issues={"type": "array", "items": issue})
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


def read_findings(folder):
    """Check that a collected result still has its report and the evidence it cites."""
    try:
        report = (folder / "report.md").read_text(encoding="utf-8")
        data = json.loads((folder / "findings.json").read_text(encoding="utf-8"))
        if not report.strip() or not isinstance(data, dict):
            return None
        screens = {"type": "array", "items": TEXT}
        fields = schema(screens)["properties"]["findings"]["properties"]
        if not valid(data.get("issues"), fields["issues"]):
            return None
        if "reproduced" in data:
            if data["reproduced"] not in ("yes", "no", "unclear") or not valid(data.get("note"), TEXT):
                return None
            evidence = data.get("evidence")
        else:
            if not valid(data.get("score"), fields["score"]):
                return None
            evidence = re.findall(r"\[([0-9]+)\]\(\1\.png\)", report)
        if not evidence or not valid(evidence, screens):
            return None
        for numbers in [evidence, *(issue["screens"] for issue in data["issues"])]:
            if not numbers or any(not re.fullmatch(r"[0-9]{2,}", n)
                                  or not (folder / f"{n}.png").stat().st_size for n in numbers):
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
