"""Adapt trusted local inputs to the restricted tester and collection layout."""
from argparse import Namespace
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback

import agent_status
from codex_runner import run
from local_tools import temporary_workspace, tool_environment


class SetupError(Exception):
    """Only fixed guidance is safe to show outside the private results."""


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

    def test(self, persona, device_env, app_id, settings, *, on_complete=None):
        pid = persona["id"]
        (self.results / pid).mkdir(exist_ok=True)
        env = tool_environment()
        env.update(device_env)
        color_filter = persona["device"].get("color_filter") or ""
        env.update(COLOR_FILTER=color_filter, MOBILE_PLATFORM=persona["platform"], PERSONA=pid,
                   MODEL=self.args.model.removeprefix("codex:"), APP_ID=app_id, GEO=",".join(map(str, persona["geo"])))
        for name in ("CODEX_MAX_ACTIONS", "CODEX_TIMEOUT_MINUTES"):
            if name in os.environ:
                env[name] = os.environ[name]
        if color_filter:
            settings += f" Screenshots use the {color_filter} color filter."
        with self.workspace(env), (self.results / "runner.log").open("w") as diagnostics:
            with redirect_stderr(diagnostics):
                run.run(settings, chatgpt=True)
            if on_complete is None:
                return
            status, _ = agent_status.classify("results/agent-output.json", "results/agent-errors.txt")
            if status == "finished":
                with redirect_stdout(diagnostics):
                    on_complete(pid, app_id)


def summarize(root, run_dir, log):
    with (run_dir / "SUMMARY.md").open("wb") as output:
        subprocess.run([sys.executable, root / "scripts/summarize.py", run_dir],
                       env=tool_environment(), stdout=output, stderr=log, check=True)


def run_persona(root, run, args, persona, launch, **device_options):
    results = run / persona["id"] / "results"
    results.mkdir(parents=True)
    # The runner replaces this record with its measured outcome. An interrupt
    # during device setup can occur before even the first CLI event exists.
    status = dict(agent="codex", persona=persona["id"], model=args.model.removeprefix("codex:"), status="incomplete")
    (results / "agent-output.json").write_text(json.dumps(status) + "\n")
    with (results / "device.log").open("wb", buffering=0) as log:
        try:
            with temporary_workspace() as work:
                mission = LocalMission(root, work, results, args)
                launch(mission, persona, log, **device_options)
        except SetupError:
            raise
        except Exception:
            log.write(traceback.format_exc().encode())
            platform = "iOS" if persona["platform"] == "ios" else "Android"
            raise SetupError(f"{platform} run failed. Check the saved device.log.")
