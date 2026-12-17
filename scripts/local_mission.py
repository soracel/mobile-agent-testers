"""Adapt trusted local inputs to the restricted tester and collection layout."""
from argparse import Namespace
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys

import agent_status
from codex_runner import run
import ecr_trace
from local_tools import tool_environment


def tester_path(root):
    shim = root / "scripts/android/shim/adb"
    path = str(shim.parent) + os.pathsep + os.environ["PATH"]
    # A path separator in the checkout name can make adb resolve to another tool.
    if shutil.which("adb", path=path) != str(shim):
        raise ValueError("Check the executable scripts/android/shim/adb and the checkout path.")
    return path


@dataclass
class LocalMission:
    root: Path
    work: Path
    results: Path
    args: Namespace

    @contextmanager
    def workspace(self, env):
        """Provide the runner's relative paths without writing into the checkout."""
        root, work, args = self.root, self.work, self.args
        (work / "results").symlink_to(self.results)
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
            shutil.copyfile(work / "bug_report.md", self.results / "bug_report.md")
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

    def android(self, persona, device_env, app_id):
        pid = persona["id"]
        folder = self.results / pid
        folder.mkdir()
        log = folder / "actions.tsv"
        log.touch()
        device = persona["device"]
        env = tool_environment()
        env.update(device_env)
        env.update(PATH=tester_path(self.root),
                   ECR_ACTION_LOG=str(log), COLOR_FILTER=device.get("color_filter") or "",
                   MOBILE_PLATFORM="android", PERSONA=pid,
                   MODEL=self.args.model.removeprefix("codex:"), APP_ID=app_id, GEO=",".join(map(str, persona["geo"])))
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
        with self.workspace(env), (self.results / "runner.log").open("w") as diagnostics:
            with redirect_stderr(diagnostics):
                run.run(settings, chatgpt=True)
            # Text can be noted before dispatch. Only replay a verified mission.
            status, _ = agent_status.classify("results/agent-output.json", "results/agent-errors.txt")
            if status != "finished":
                return
            with redirect_stdout(diagnostics):
                ecr_trace.main([f"results/{pid}", "--persona", pid, "--app-id", app_id,
                                "--agent-output", "results/agent-output.json"])


def summarize(root, run_dir, log):
    with (run_dir / "SUMMARY.md").open("wb") as output:
        subprocess.run([sys.executable, root / "scripts/summarize.py", run_dir],
                       env=tool_environment(), stdout=output, stderr=log, check=True)
