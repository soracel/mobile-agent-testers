"""Select a mobile mission without granting file access to the tester."""
from pathlib import Path
import re
from typing import NamedTuple

from .session import RestrictionError, require

DEFAULT = Path("AGENT_BRIEF.md")
IMPROVE = Path("briefs/improve.md")
REPRODUCE = Path("briefs/reproduce.md")


class Brief(NamedTuple):
    mission: str
    text: str = ""


def check_custom(path: Path, text: str):
    # Recognize the bundled formats even under another name. This is a
    # compatibility check. The tool gate and strict schema enforce permissions.
    if path.name in ("map.md", "repair.md") or re.search(r'"mode"\s*:\s*"map"|{{DIVERGENCE}}', text):
        raise RestrictionError("mapping and repair are unsupported, change brief to AGENT_BRIEF.md")
    standard = "AGENT_BRIEF.md" in text or ("report.md" in text and "findings.json" in text)
    other_path = re.search(r"(?!results/<persona>/)[\w.-]+/(?:report\.md|findings\.json)\b", text)
    other_format = re.search(
        r'\b(?:write|save|return|output|produce|submit)\b[^\n]*?'
        r'(?:\b(?:csv|tsv|xml|html|pdf|ya?ml|jsonl|txt)\b|(?:^|\s|[`\'"])(?:/|\.\./|~/)|'
        r'\b(?!report\.md\b|findings\.json\b|AGENT_BRIEF\.md\b)[\w-]+\.(?:md|json)\b)|'
        r'\b(?:skip|omit|instead of|do not write)\s+[`"]?(?:report\.md|findings\.json)\b|'
        r'\b(?:json|markdown|plain text)[ -]only\b', text, re.I)
    require(standard and not other_path and not other_format,
            "a custom brief that follows AGENT_BRIEF.md and keeps only report.md and findings.json")


def select_brief(path: Path) -> Brief:
    require(path == DEFAULT or (path.parts[:1] == ("briefs",) and path.suffix == ".md"),
            "brief (use AGENT_BRIEF.md or a Markdown file under briefs/)")
    try:
        require(".." not in path.parts and path.resolve() == Path.cwd() / path and path.is_file(),
                "a readable brief without symlinks")
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError, RuntimeError) as error:
        raise RestrictionError("a readable UTF-8 brief") from error
    if path == DEFAULT:
        return Brief("explore")
    if path == IMPROVE:
        return Brief("improve")
    if path == REPRODUCE:
        return Brief("reproduce")
    check_custom(path, text)
    return Brief("custom", text)
