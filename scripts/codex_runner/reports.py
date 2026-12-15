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
