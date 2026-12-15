"""Permissions expected at every Claude Code persona run, including web."""

BUILTIN_TOOLS = ["Bash", "Read", "Write", "Edit"]
READ_RULES = [
    "Read(AGENT_BRIEF.md)",
    "Read(briefs/**)",
    "Read(personas.json)",
    "Read(bug_report.md)",
    "Read(results/**)",
]
