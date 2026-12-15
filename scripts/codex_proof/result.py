"""Structured output for the fixture's pairing brief."""
from codex_runner.reports import TEXT, check_evidence, schema, valid

SCHEMA = schema({"type": "array", "items": {"type": "string", "enum": ["01", "02"]}}, receipt=TEXT)


def validate(result, receipt):
    if not valid(result, SCHEMA) or result["receipt"] != receipt or result["screens"] != ["01", "02"]:
        raise ValueError("report or receipt")
    check_evidence(result)
