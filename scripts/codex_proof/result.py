"""Structured output for the fixture's pairing brief."""
import re


def record(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


TEXT = {"type": "string"}
SCREENS = {"type": "array", "items": {"type": "string", "enum": ["01", "02"]}}
ISSUE = record(title=TEXT, screen=TEXT, screens=SCREENS,
               severity={"type": "string", "enum": ["blocker", "major", "minor", "cosmetic"]})
SCHEMA = record(report=TEXT, receipt=TEXT, screens=SCREENS,
                findings=record(score={"type": "integer"}, issues={"type": "array", "items": ISSUE}))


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


def validate(result, receipt):
    if not valid(result, SCHEMA) or result["receipt"] != receipt or result["screens"] != ["01", "02"]:
        raise ValueError("report or receipt")
    if any(not issue["screens"] for issue in result["findings"]["issues"]):
        raise ValueError("missing evidence")
    # Evidence links belong to the runner. The narrative is plain text.
    if re.search(r"\.png|!\[|\]\(|<|(?:screen(?:shot)?|capture)\s*#?\d", result["report"], re.I):
        raise ValueError("inline evidence")
