"""Adapt trusted local inputs to the restricted tester and collection layout."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import os
from pathlib import Path
import shutil
import subprocess
import sys

from codex_runner import run
import ecr_trace
from local_tools import tool_environment


@contextmanager
def workspace(root, work, results, args, env):
    """Provide the runner's relative paths without writing into the checkout."""
    (work / "results").symlink_to(results)
    (work / "scripts").symlink_to(root / "scripts")
    for name in ("personas.json", "AGENT_BRIEF.md"):
        shutil.copyfile(root / name, work / name)
    brief = args.brief.resolve()
    if brief == root / "AGENT_BRIEF.md":
        env["BRIEF"] = "AGENT_BRIEF.md"
    else:
        (work / "briefs").mkdir()
        env["BRIEF"] = str(brief.relative_to(root)) if brief in (
            root / "briefs/improve.md", root / "briefs/reproduce.md") else "briefs/custom.md"
        shutil.copyfile(brief, work / env["BRIEF"])
    if args.bug_report:
        shutil.copyfile(args.bug_report, work / "bug_report.md")
        shutil.copyfile(work / "bug_report.md", results / "bug_report.md")
    if "CODEX_HOME" in os.environ:
        env["CODEX_HOME"] = str(Path(os.environ["CODEX_HOME"]).absolute())
    cwd, previous = Path.cwd(), os.environ.copy()
    try:
        os.chdir(work)
        os.environ.clear()
        os.environ.update(env)
        yield
    finally:
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(previous)


def test_android(root, work, results, args, persona, emulator, app_id):
    pid = persona["id"]
    folder = results / pid
    folder.mkdir()
    log = folder / "actions.tsv"
    log.touch()
    device = persona["device"]
    env = tool_environment()
    env.update(PATH=str(root / "scripts/android/shim") + os.pathsep + env["PATH"],
               ANDROID_SERIAL=emulator.serial, ECR_REAL_ADB=emulator.tools["adb"], ECR_ACTION_LOG=str(log),
               ECR_AVD_NAME=emulator.name, COLOR_FILTER=device.get("color_filter") or "",
               MOBILE_PLATFORM="android", PERSONA=pid,
               MODEL=args.model.removeprefix("codex:"), APP_ID=app_id, GEO=",".join(map(str, persona["geo"])))
    for name in ("CODEX_MAX_ACTIONS", "CODEX_TIMEOUT_MINUTES"):
        if name in os.environ:
            env[name] = os.environ[name]
    settings = (f"Device: {device['name']}, font scale x{device['font_scale']}, theme {device['theme']}, "
                f"language {persona['locale']}.")
    if device.get("increase_contrast"):
        settings += " High contrast text on."
    if device.get("network"):
        settings += f" {device['network']} network."
    if device.get("color_filter"):
        settings += f" Screenshots use the {device['color_filter']} color filter."
    with workspace(root, work, results, args, env), (results / "runner.log").open("w") as diagnostics:
        with redirect_stderr(diagnostics):
            run.run(settings, chatgpt=True)
        with redirect_stdout(diagnostics):
            ecr_trace.main([f"results/{pid}", "--persona", pid, "--app-id", app_id,
                            "--agent-output", "results/agent-output.json"])


def summarize(root, run_dir, log):
    with (run_dir / "SUMMARY.md").open("wb") as output:
        subprocess.run([sys.executable, root / "scripts/summarize.py", run_dir],
                       env=tool_environment(), stdout=output, stderr=log, check=True)
