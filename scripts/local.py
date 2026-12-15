"""Check a whole local run before building or starting any devices."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from local_build import check_builds
from local_devices import android_devices, ios_devices
from local_tools import check_host, probe, read_text

ROOT = Path(__file__).resolve().parents[1]
PRIVACY = """Local results stay in plaintext under runs/ (Git-ignored). No artifacts are uploaded.
During a run the model receives screenshots, visible text, the persona, device details,
the brief and any bug report. Local host blocking is off by default."""


class LocalParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes arbitrary values (even whole build commands) in errors.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid check arguments. See python3 scripts/local.py check --help.\n")


def select(personas, platform, raw, errors):
    ids = [item.strip() for item in ",".join(raw).split(",") if item.strip()]
    if ids == ["none"]:
        return []
    if ids == ["all"]:
        return [p for p in personas.values() if p["platform"] == platform]
    selected = []
    for position, pid in enumerate(ids, 1):
        if pid not in personas:
            errors.append(f"Unknown persona at position {position} in --{platform}. Choose from personas.json.")
        elif personas[pid]["platform"] != platform:
            errors.append(f"{pid} belongs to {personas[pid]['platform']}. Remove it from --{platform}.")
        else:
            selected.append(personas[pid])
    return selected


def budget(name, default, errors):
    value = os.getenv(name, str(default))
    if not re.fullmatch(r"[1-9][0-9]*", value):
        errors.append(f"Set {name} to a positive whole number or unset it for {default}.")
    return value


def check_codex(model, errors):
    if not re.fullmatch(r"codex:[A-Za-z0-9][A-Za-z0-9._-]*", model):
        errors.append("Select a model with --model codex:<model-id>.")
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL", "LLM_BASE_URL"):
        if os.getenv(name):
            errors.append(f"Unset {name} to use the saved ChatGPT sign-in.")
    if probe("codex", "login", "status") != "Logged in using ChatGPT":
        errors.append("Install Codex CLI and use codex login to sign in with ChatGPT. API billing is disabled.")


def check_brief(brief, report, errors):
    if report is not None and brief == ROOT / "AGENT_BRIEF.md":
        brief = ROOT / "briefs/reproduce.md"
    if not brief.exists():
        brief = ROOT / brief
    text = read_text(brief)
    if brief.name in ("map.md", "repair.md") or re.search(r'"mode"\s*:\s*"map"|{{DIVERGENCE}}', text):
        errors.append("Mapping and repair are unsupported. Choose --brief AGENT_BRIEF.md.")
    elif "AGENT_BRIEF.md" not in text and not ("report.md" in text and "findings.json" in text):
        errors.append("Use a readable UTF-8 --brief that follows AGENT_BRIEF.md or specifies report.md and findings.json.")
    if brief.name == "reproduce.md" or "bug_report.md" in text or report is not None:
        if not read_text(report):
            errors.append("Provide a nonempty local UTF-8 file with --bug-report for reproduction.")


def main():
    parser = LocalParser(description=__doc__, epilog=PRIVACY, allow_abbrev=False)
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--android", action="append", default=[], help="Android IDs, comma-separated, all or none")
    parser.add_argument("--ios", action="append", default=[], help="iOS IDs, comma-separated, all or none")
    parser.add_argument("--model", default="", help="Required, codex:<model-id>")
    parser.add_argument("--brief", type=Path, default=ROOT / "AGENT_BRIEF.md", help="Default: AGENT_BRIEF.md")
    parser.add_argument("--bug-report", type=Path, help="Local UTF-8 file with reproduction steps")
    parser.add_argument("--app-dir", type=Path, default=ROOT / "demo-app", help="Trusted project (default: demo-app)")
    parser.add_argument("--android-build", help="Trusted custom command producing --apk-path")
    parser.add_argument("--ios-build", help="Trusted custom command producing --ios-app-path")
    parser.add_argument("--apk-path", type=Path, help="Prebuilt Android APK or custom build output")
    parser.add_argument("--ios-app-path", type=Path, help="Prebuilt Simulator .app or custom build output")
    args = parser.parse_args()

    print(PRIVACY, flush=True)
    errors: list[str] = []
    personas = {p["id"]: p for p in json.loads((ROOT / "personas.json").read_text(encoding="utf-8"))}
    android = select(personas, "android", args.android, errors)
    ios = select(personas, "ios", args.ios, errors)
    if not android and not ios:
        errors.append("Select at least one persona with --android or --ios.")
    check_host(errors)
    check_codex(args.model, errors)
    actions = budget("CODEX_MAX_ACTIONS", 40, errors)
    minutes = budget("CODEX_TIMEOUT_MINUTES", 20, errors)
    check_brief(args.brief, args.bug_report, errors)
    if android:
        android_devices(android, errors)
    if ios:
        ios_devices(ios, errors)
    check_builds(args, android, ios, errors)

    if errors:
        sys.stdout.flush()
        print("Local check failed. Fix these prerequisites:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(f"Local check passed. ChatGPT sign-in. Budget per persona: {actions} actions, {minutes} minutes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
