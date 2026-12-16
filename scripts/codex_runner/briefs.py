"""Select a mobile mission without granting file access to the tester."""
from pathlib import Path
import re
from typing import NamedTuple

from .session import RestrictionError, require

DEFAULT = Path("AGENT_BRIEF.md")
IMPROVE = Path("briefs/improve.md")
REPRODUCE = Path("briefs/reproduce.md")
UNSUPPORTED = ("map.md", "repair.md")
OUTPUTS = {"report.md", "findings.json"}


class Brief(NamedTuple):
    mission: str
    text: str = ""


def alternate_output(text: str) -> bool:
    # Inspect requests for deliverables, including Markdown lists. An in-app
    # task like "return to the PDF viewer" does not request a PDF report.
    plain = re.sub(r"[`*'\"~]", "", text.lower()).replace("results/<persona>/", "")
    for clause in re.split(r"(?<=[.!?])\s+", plain):
        if re.search(r"\b(?:skip|omit|instead of|do not write)\s+(?:report\.md|findings\.json)\b", clause):
            return True
        directive = re.search(r"\b(?:write|save|return(?!\s+to\b)|outputs?|produce|submit|deliverables?)\b", clause)
        if not directive:
            continue
        output = clause[directive.end():]
        if re.search(r"(?:^|\s)(?:/|\.\./)", output):
            return True
        if re.search(r"\b(?:json|markdown|plain text)[ -]only\b|\bonly (?:json|markdown|plain text)\b", output):
            return True
        files = set(re.findall(r"[\w./-]+\.(?:md|json|csv|tsv|xml|html|pdf|ya?ml|jsonl|txt)\b", output))
        if files - OUTPUTS or (files and "only" in output and files != OUTPUTS):
            return True
        # "Save a PDF to Favorites" describes an app action. Require an
        # explicit report or format cue for ambiguous save/submit instructions.
        if directive[0] in ("save", "submit") and not re.search(r"\b(?:as|format|only|report|results?|findings)\b", output):
            continue
        if re.search(r"\b(?:csv|tsv|xml|html|pdf|ya?ml|jsonl|txt)\b", output):
            return True
    return False


def check_custom(path: Path, text: str):
    # Recognize the bundled formats even under another name. This is a
    # compatibility check. The tool gate and strict schema enforce permissions.
    if path.name in UNSUPPORTED or re.search(r'"mode"\s*:\s*"map"|{{DIVERGENCE}}|briefs/(?:map|repair)\.md', text):
        raise RestrictionError("mapping and repair are unsupported, change brief to AGENT_BRIEF.md")
    standard = "AGENT_BRIEF.md" in text or all(name in text for name in OUTPUTS)
    require(standard and not alternate_output(text),
            "a custom brief that follows AGENT_BRIEF.md and keeps only report.md and findings.json")


def read_input(path: Path, label: str) -> str:
    try:
        require(".." not in path.parts and path.resolve() == Path.cwd() / path and path.is_file(),
                f"a readable {label} without symlinks")
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError, RuntimeError) as error:
        raise RestrictionError(f"a readable UTF-8 {label}") from error
    require(text, f"a nonempty {label}")
    return text


def select_brief(path: Path) -> Brief:
    require(path == DEFAULT or (Path("briefs") in path.parents and path.suffix == ".md"),
            "brief (use AGENT_BRIEF.md or a Markdown file under briefs/)")
    text = read_input(path, "brief")
    if path == DEFAULT:
        return Brief("explore", text)
    if path == IMPROVE:
        return Brief("improve")
    if path == REPRODUCE:
        return Brief("reproduce")
    check_custom(path, text)
    return Brief("custom", text)
