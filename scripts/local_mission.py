"""Adapt trusted local inputs to the restricted tester and collection layout."""
from argparse import Namespace
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback

import agent_status
from codex_runner import run
import ecr_trace
from local_tools import tool_environment


class SetupError(Exception):
    """Only fixed guidance is safe to show outside the private results."""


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
        device = persona["device"]
        log = self.results / persona["id"] / "actions.tsv"
        log.parent.mkdir()
        log.touch()
        device_env.update(PATH=tester_path(self.root), ECR_ACTION_LOG=str(log))
        settings = (f"Device: {device['name']}, font scale x{device['font_scale']}, theme {device['theme']}, "
                    f"language {persona['locale']}.")
        if device.get("increase_contrast"):
            settings += " High contrast text on."
        if device.get("network"):
            settings += f" {device['network']} network."
        self.test(persona, device_env, app_id, settings)

    def test(self, persona, device_env, app_id, settings):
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
            if persona["platform"] != "android":
                return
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


def run_local(root, args, persona, launch, *inputs):
    runs = root / "runs"
    runs.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="local-", dir=runs))
    results = run / persona["id"] / "results"
    results.mkdir(parents=True)
    print(f"Private results: runs/{run.name}/", flush=True)
    with (results / "device.log").open("wb", buffering=0) as log:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                mission = LocalMission(root, Path(tmp), results, args)
                launch(mission, persona, log, *inputs)
            summarize(root, run, log)
        except SetupError as error:
            print(error)
            return 1
        except Exception:
            log.write(traceback.format_exc().encode())
            platform = "iOS" if persona["platform"] == "ios" else "Android"
            print(f"{platform} run failed. Check the saved device.log.")
            return 1
    return 0
