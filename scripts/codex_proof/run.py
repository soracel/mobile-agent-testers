"""Opt-in restricted Codex proof. Uses the local ChatGPT sign-in."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading

from gate import gate
from result import SCHEMA
from session import BRIEF, MODEL, Session, ProofError, require

VERSION = "codex-cli 0.177.1"
HERE = Path(__file__).resolve().parent
DISABLE = """apps plugins shell_tool shell_snapshot view_image multi_agent_v2
tool_search_always_defer_mcp_tools mcp_lazy_stdio_startup image_generation
computer_use browser_use in_app_browser hooks goals sleep_tool tool_search
code_mode code_mode_only""".split()


def command(cli, work, port, env):
    # Take only the pinned model, with no shell, file editing or deferred tools.
    catalog = subprocess.run([cli, "debug", "models", "--bundled"], cwd=work,
                             env=env, capture_output=True, check=True, timeout=15)
    model, = [m for m in json.loads(catalog.stdout)["models"] if m["slug"] == MODEL]
    model.update(shell_type="disabled", apply_patch_tool_type=None, supports_search_tool=False,
                 experimental_supported_tools=[], use_responses_lite=False)
    model.pop("tool_mode", None)
    model.pop("multi_agent_version", None)
    (work / "catalog.json").write_text(json.dumps({"models": [model]}))
    (work / "schema.json").write_text(json.dumps(SCHEMA))
    config = {
        "model_catalog_json": str(work / "catalog.json"), "web_search": "disabled",
        "approval_policy": "never", "agents.enabled": False, "project_doc_max_bytes": 0,
        "model_provider": "fixture", "model_providers.fixture.name": "fixture",
        "model_providers.fixture.base_url": f"http://127.0.0.1:{port}",
        "model_providers.fixture.wire_api": "responses",
        "model_providers.fixture.requires_openai_auth": True,
        "model_providers.fixture.env_http_headers.X-Proof-Session": "PROOF_SESSION",
        "model_providers.fixture.supports_websockets": False,
        "model_providers.fixture.request_max_retries": 0,
        "model_providers.fixture.stream_max_retries": 0,
        "mcp_servers.device.command": "/usr/bin/env",
        "mcp_servers.device.args": ["-i", sys.executable, "-I", "-S", str(HERE / "device.py"), str(work / "fixture")],
        "mcp_servers.device.required": True,
        "mcp_servers.device.default_tools_approval_mode": "approve",
        "mcp_servers.device.enabled_tools": ["screen", "submit"],
    }
    args = [cli, "--no-daemon", "exec", "--ephemeral", "--strict-config", "--skip-git-repo-check",
            "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only", "--json",
            "--output-schema", "schema.json", "-m", MODEL]
    for key, value in config.items():
        args.extend(["-c", f"{key}={json.dumps(value)}"])
    for feature in DISABLE:
        args.extend(["--disable", feature])
    return args + ["-"]


def run():
    cli = shutil.which("codex")
    env = {"PATH": os.defpath, "HOME": str(Path.home())}
    if not cli or subprocess.run([cli, "--version"], env=env, capture_output=True, check=True,
                                 timeout=15).stdout.strip() != VERSION.encode():
        print(f"Stopped. Install {VERSION} for this proof.")
        return 1
    login = subprocess.run([cli, "login", "status"], env=env, capture_output=True, timeout=15)
    require(login.returncode == 0 and b"Logged in using ChatGPT" in login.stderr, "ChatGPT login")
    codes = secrets.SystemRandom().sample(range(10000), 2)
    session = Session(*(f"{n:04d}" for n in codes))
    env["PROOF_SESSION"] = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as tmp, gate(session, env["PROOF_SESSION"]) as server:
        work = Path(tmp)
        (work / "fixture").write_text(f"{session.code} {session.receipt}")
        args = command(cli, work, server.server_port, env)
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
    except ProofError as exc:
        print(f"Stopped. Check {exc}.")
        sys.exit(1)
    except Exception as exc:
        print(f"Stopped. Restricted proof failed ({type(exc).__name__}).")
        sys.exit(1)
