"""Check local prerequisites or run Android and iOS personas sequentially."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import traceback

from codex_runner.briefs import check_custom
from codex_runner.cli import VERSION, chatgpt_login, model_catalog, valid_model_id
from codex_runner.limits import budgets
from codex_runner.session import RestrictionError
from local_android import run_android, tester_path
from local_build import check_builds, prepare_apps
from local_devices import android_devices, ios_devices
from local_ios import run_ios
from local_mission import SetupError, run_persona, summarize
from local_tools import INTERRUPTS, check_host, defer_interrupts, probe, read_text, temporary_workspace, tool_environment

ROOT = Path(__file__).resolve().parents[1]
PRIVACY = """Local results stay in plaintext under runs/ (Git-ignored). No artifacts are uploaded.
During a run the model receives screenshots, visible text, the persona, device details,
the brief and any bug report. Local host blocking is off by default."""


class LocalParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes arbitrary values (even whole build commands) in errors.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid arguments. See python3 scripts/local.py --help.\n")


def load_personas(errors):
    try:
        records = json.loads((ROOT / "personas.json").read_text(encoding="utf-8"))
        personas = {p["id"]: p for p in records if isinstance(p["id"], str) and p["platform"]}
        if len(personas) == len(records):
            return personas
    except (OSError, ValueError, TypeError, KeyError):
        pass
    errors.append("Check personas.json for valid records with unique IDs and platforms.")
    return {}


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


def check_codex(model, errors, *, running):
    initial = len(errors)
    selected = model.removeprefix("codex:")
    if not model.startswith("codex:") or not valid_model_id(selected):
        errors.append("Select a model with --model codex:<model-id>.")
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_ACCESS_TOKEN", "OPENAI_BASE_URL", "LLM_BASE_URL"):
        if os.getenv(name):
            errors.append(f"Unset {name} to use the saved ChatGPT sign-in.")
    env = tool_environment()
    if not chatgpt_login("codex", env):
        errors.append("Install Codex CLI and use codex login to sign in with ChatGPT. API billing is disabled.")
    if running and probe("codex", "--version") != VERSION:
        errors.append(f"Install {VERSION} for the restricted tester.")
    if len(errors) != initial:
        return
    # The restricted session uses the bundled model definition, which can
    # outlive support for that model on the signed-in ChatGPT account.
    for bundled in (True, False):
        try:
            models = model_catalog("codex", env, bundled=bundled)
            if not any(m["slug"] == selected and "image" in m["input_modalities"] for m in models):
                errors.append("Choose an image-capable --model listed by both codex debug models "
                              "and codex debug models --bundled.")
                return
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
            errors.append("Cannot read the Codex model catalog. Check codex debug models and the CLI version.")
            return


def block_hosts(values, errors):
    hosts = []
    for value in values:
        names = value.lower().replace(",", " ").split()
        if not names:
            errors.append("Supply a hostname with --block-hosts or omit it.")
        for host in names:
            labels = host.split(".")
            if (len(host) > 253 or len(labels) < 2 or labels[-1].isdigit()
                    or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
                errors.append("Use exact DNS names without wildcards, IPs or URLs in --block-hosts.")
            elif host not in hosts:
                hosts.append(host)
    return hosts


def check_brief(brief, report, errors):
    if not brief.exists():
        brief = ROOT / brief
    if report is not None and brief.resolve() == ROOT / "AGENT_BRIEF.md":
        brief = ROOT / "briefs/reproduce.md"
    text = read_text(brief)
    try:
        check_custom(brief, text)
    except RestrictionError as error:
        errors.append(f"Check --brief ({error}).")
    if brief.name == "reproduce.md" or "bug_report.md" in text or report is not None:
        if not read_text(report):
            errors.append("Provide a nonempty local UTF-8 file with --bug-report for reproduction.")
    return brief


def interrupted(signum, frame):
    # Let the runner unwind its process groups and disposable workspace once.
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)
    print("Local run interrupted. Keeping partial results.", file=sys.stderr)
    raise SystemExit(128 + signum)


def run_local(args, inputs, android, ios, tools, packages, targets):
    runs = ROOT / "runs"
    runs.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="local-", dir=runs))
    print(f"Private results: runs/{run.name}/", flush=True)
    with (run / "local.log").open("wb", buffering=0) as log:
        try:
            with temporary_workspace() as work:
                apps = prepare_apps(args.app_dir, inputs, work, run, tools, targets)
                try:
                    for persona in android:
                        run_persona(ROOT, run, args, persona, run_android, app=apps["android"],
                                    tools=tools, package=packages[persona["id"]])
                    for persona in ios:
                        run_persona(ROOT, run, args, persona, run_ios, app=apps["ios"], target=targets[persona["id"]])
                finally:
                    with defer_interrupts():
                        summarize(ROOT, run, log)
        except SetupError as error:
            print(error)
            return 1
        except Exception:
            log.write(traceback.format_exc().encode())
            print("Local run failed. Check the saved local.log.")
            return 1
    return 0


def main():
    parser = LocalParser(description=__doc__, epilog=PRIVACY, allow_abbrev=False)
    parser.add_argument("command", choices=["check", "run"])
    parser.add_argument("--android", action="append", default=[], help="Android IDs, comma-separated, all or none")
    parser.add_argument("--ios", action="append", default=[], help="iOS IDs, comma-separated, all or none")
    parser.add_argument("--model", default="", help="Required, codex:<model-id>")
    parser.add_argument("--brief", type=Path, default=ROOT / "AGENT_BRIEF.md", help="Default: AGENT_BRIEF.md")
    parser.add_argument("--bug-report", type=Path, help="Local UTF-8 file with reproduction steps")
    parser.add_argument("--block-hosts", action="append", default=[], help="Exact DNS names, space or comma separated")
    parser.add_argument("--app-dir", type=Path, default=ROOT / "demo-app", help="Trusted project (default: demo-app)")
    parser.add_argument("--android-build", help="Trusted custom command producing --apk-path")
    parser.add_argument("--ios-build", help="Trusted custom command producing --ios-app-path")
    parser.add_argument("--apk-path", type=Path, help="Prebuilt Android APK or custom build output")
    parser.add_argument("--ios-app-path", type=Path, help="Prebuilt Simulator .app or custom build output")
    args = parser.parse_args()

    print(PRIVACY, flush=True)
    errors: list[str] = []
    args.block_hosts = block_hosts(args.block_hosts, errors)
    personas = load_personas(errors)
    android = select(personas, "android", args.android, errors)
    ios = select(personas, "ios", args.ios, errors)
    if not android and not ios:
        errors.append("Select at least one persona with --android or --ios.")
    # Each persona owns one results directory, including on case-insensitive Macs.
    if len({p["id"].casefold() for p in android + ios}) != len(android) + len(ios):
        errors.append("Select each persona only once. IDs must be distinct ignoring case.")
    check_host(errors)
    check_codex(args.model, errors, running=args.command == "run")
    if args.command == "run" and android:
        try:
            tester_path(ROOT)
        except ValueError as path_error:
            errors.append(str(path_error))
    actions, minutes = budgets(errors)
    args.brief = check_brief(args.brief, args.bug_report, errors)
    tools, packages = android_devices(android, errors) if android else ({}, {})
    targets = ios_devices(ios, errors) if ios else {}
    inputs = check_builds(args, android, ios, errors, ios_targets=targets)

    if errors:
        sys.stdout.flush()
        print("Local check failed. Fix these prerequisites:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(f"Local check passed. ChatGPT sign-in. Budget per persona: {actions} actions, {minutes} minutes.")
    if args.command == "run":
        os.umask(0o077)
        for sig in INTERRUPTS:
            signal.signal(sig, interrupted)
        return run_local(args, inputs, android, ios, tools, packages, targets)
    return 0


if __name__ == "__main__":
    sys.exit(main())
