"""Run one restricted mobile mission after device setup."""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import traceback

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import agent_status  # noqa: E402
from codex_runner.briefs import select_brief  # noqa: E402
from codex_runner.cli import VERSION, command, pinned_cli, valid_model_id  # noqa: E402
from codex_runner.device import PLATFORMS  # noqa: E402
from codex_runner.exploration import Exploration, prompt  # noqa: E402
from codex_runner.gate import ProviderError, gate, provider_reason  # noqa: E402
from codex_runner.limits import budgets  # noqa: E402
from codex_runner.session import RestrictionError, require  # noqa: E402

RESULTS = Path("results")


def expire(signum, frame):
    raise TimeoutError("mission timed out")


def execute(args, work, env, session, server, minutes):
    """Bound the whole session, including MCP calls and any pending model request."""
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    signal.signal(signal.SIGALRM, expire)
    with (RESULTS / "agent-events.jsonl").open("wb") as output, (RESULTS / "agent-errors.txt").open("wb") as errors:
        with subprocess.Popen(args, cwd=work, env=env, stdin=subprocess.PIPE, stdout=output, stderr=errors,
                              start_new_session=True) as proc:
            try:
                signal.alarm(minutes * 60)
                proc.communicate(session.brief.encode())
                server.shutdown()
            except (TimeoutError, KeyboardInterrupt, SystemExit) as error:
                # Do not wait on the provider thread. Its listener closes on
                # leaving the gate and a timed-out response cannot be dispatched.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if not isinstance(error, TimeoutError):
                    raise
                return None
            finally:
                signal.alarm(0)
    return proc.returncode


def runtime_failure(code, failure, terminal):
    if code is None or isinstance(failure, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(failure, ProviderError):
        # The gate returns a generic 400 to the CLI even for quota and auth errors.
        return failure.reason
    if failure:
        return "error"
    if terminal.get("type") in ("turn.failed", "error"):
        return provider_reason(terminal.get("error", terminal))
    if code:
        return "error"
    return None


def finish(session, code, failure, *, hosted=True):
    if code is not None and not session.started and (failure or code):
        raise RestrictionError("the required MCP server and allowed tools") from failure
    status = dict(agent="codex", model=session.model, persona=session.folder.name, mission=session.mission,
                  exit_status=code, status="incomplete", actions=session.performed_actions)
    try:
        events = [json.loads(line) for line in (RESULTS / "agent-events.jsonl").read_bytes().splitlines()]
    except (OSError, ValueError):
        # A killed process can leave a partial line. Keep the original file for collection.
        events = []
    terminal = events[-1] if events and isinstance(events[-1], dict) else {}
    if terminal.get("type") in ("turn.completed", "turn.failed", "error"):
        status["terminal_event"] = terminal["type"]
        status["usage"] = agent_status.token_usage(terminal.get("usage"))
    reason = runtime_failure(code, failure, terminal)
    if reason:
        status["reason"] = reason
        if failure:
            traceback.print_exception(type(failure), failure, failure.__traceback__)
    else:
        try:
            session.finish(code, events)
            status["status"] = "complete"
        except Exception:
            status["reason"] = "invalid_result"
            traceback.print_exc()
    output = RESULTS / "agent-output.json"
    output.write_text(json.dumps(status) + "\n")
    agent_status.publish(session.folder.name, *agent_status.codex_status(status), runner=hosted)


def run(settings, *, chatgpt=False):
    env = {"PATH": os.defpath, "HOME": str(Path.home())}
    cli = pinned_cli(env)
    key = os.environ.pop("OPENAI_API_KEY", "")
    if chatgpt:
        require(not key, "ChatGPT sign-in without an API key")
        if "CODEX_HOME" in os.environ:
            env["CODEX_HOME"] = os.environ["CODEX_HOME"]
        login = subprocess.run([cli, "login", "status"], env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=15)
        require(login.returncode == 0 and login.stdout.strip() == b"Logged in using ChatGPT", "ChatGPT sign-in")
    else:
        require(key.strip(), "OPENAI_API_KEY")
    model = os.environ.get("MODEL", "")
    require(valid_model_id(model), "codex:<model-id>")
    selected = select_brief(Path(os.environ["BRIEF"]))
    platform = os.environ["MOBILE_PLATFORM"]
    persona, = [p for p in json.loads(Path("personas.json").read_text(encoding="utf-8"))
                if p["id"] == os.environ["PERSONA"] and p["platform"] == platform]
    folder = RESULTS / persona["id"]
    for path in (folder / "report.md", folder / "findings.json"):
        path.unlink(missing_ok=True)
    errors: list[str] = []
    limit, minutes = budgets(errors, hosted=os.environ.get("GITHUB_ACTIONS") == "true")
    require(not errors, " ".join(errors))
    brief = prompt(persona, settings, limit, minutes, selected)
    env["MOBILE_SESSION"] = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        if not chatgpt:
            env["CODEX_HOME"] = str(work)
        session = Exploration(model, brief, folder, work / "screen.json", limit, platform, selected.mission)
        keys = ("PATH", "HOME", "COLOR_FILTER", *PLATFORMS[platform].ENV)
        device_env = {k: os.environ[k] for k in keys if k in os.environ}
        device_env["RUNNER_TEMP"] = tmp
        device = dict(platform=platform, root=os.getcwd(), folder=str(folder), env=device_env,
                      state=str(session.state), limit=limit)
        (work / "device-input").write_text(json.dumps(device))
        with gate(session, env["MOBILE_SESSION"], key) as server:
            args = command(cli, work, server.server_port, env, session, HERE / "device.py", chatgpt=chatgpt)
            code = execute(args, work, env, session, server, minutes)
            finish(session, code, server.failure, hosted=not chatgpt)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1]))
    except RestrictionError as error:
        traceback.print_exc()
        print(f"::error::Cannot start Codex. Check {error}.")
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        print(f"::error::Check {VERSION}, the bundled model ID, and device setup.")
        sys.exit(1)
