"""Opt-in restricted Codex proof. Uses the local ChatGPT sign-in."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading

from session import BRIEF, MODEL, Session
from codex_runner.cli import VERSION, command, pinned_cli
from codex_runner.gate import gate
from codex_runner.session import RestrictionError, require

HERE = Path(__file__).resolve().parent


def run():
    env = {"PATH": os.defpath, "HOME": str(Path.home())}
    cli = pinned_cli(env)
    login = subprocess.run([cli, "login", "status"], env=env, capture_output=True, timeout=15)
    require(login.returncode == 0 and b"Logged in using ChatGPT" in login.stderr, "ChatGPT login")
    codes = secrets.SystemRandom().sample(range(10000), 2)
    session = Session(*(f"{n:04d}" for n in codes))
    env["MOBILE_SESSION"] = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as tmp, gate(session, env["MOBILE_SESSION"]) as server:
        work = Path(tmp)
        (work / "device-input").write_text(f"{session.code} {session.receipt}")
        args = command(cli, work, server.server_port, env, session, HERE / "device.py")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            proc = subprocess.run(args, input=BRIEF, cwd=work, env=env, capture_output=True,
                                  text=True, timeout=180)
        finally:
            server.shutdown()
        if server.failure:
            raise server.failure
        require(proc.returncode == 0, "CLI startup or required MCP server")
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        runs = HERE.parents[1] / "runs"
        runs.mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="codex-proof-", dir=runs))
        session.finish(proc.returncode, events, root / "results/alex")
        summary = dict(cli=VERSION, model=MODEL, exit_status=proc.returncode,
                       tools=[call["name"] for call in session.calls], verified_images=len(session.images),
                       terminal_event=events[-1]["type"], usage=events[-1]["usage"])
        (root / "proof.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Passed {VERSION}, {MODEL}. Two visual checks, one device action, one validated result.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except RestrictionError as exc:
        print(f"Stopped. Check {exc}.")
        sys.exit(1)
    except Exception as exc:
        print(f"Stopped. Restricted proof failed ({type(exc).__name__}).")
        sys.exit(1)
