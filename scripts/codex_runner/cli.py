"""Pinned Codex launcher shared by the live proof and mobile testers."""
import json
import os
import re
import shutil
import subprocess
import sys

from .session import require

VERSION = "codex-cli 0.177.1"
DISABLE = """apps plugins shell_tool shell_snapshot view_image multi_agent_v2
tool_search_always_defer_mcp_tools mcp_lazy_stdio_startup image_generation
computer_use browser_use in_app_browser hooks goals sleep_tool tool_search
code_mode code_mode_only""".split()


def valid_model_id(model):
    """An unprefixed Codex model ID, as passed to the CLI and recorded in results."""
    return isinstance(model, str) and model != "codex" and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", model) is not None


def chatgpt_login(cli, env):
    """Check the same saved login at preflight and again when starting the mission."""
    if "CODEX_HOME" in os.environ:
        env["CODEX_HOME"] = os.environ["CODEX_HOME"]
    try:
        login = subprocess.run([cli, "login", "status"], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
        return login.returncode == 0 and login.stdout.strip() == b"Logged in using ChatGPT"
    except (OSError, subprocess.SubprocessError):
        return False


def pinned_cli(env):
    cli = shutil.which("codex")
    # The npm entry point uses /usr/bin/env node. Hosted macOS installs
    # Node outside os.defpath. Keep the rest of the runner's PATH private.
    node = shutil.which("node")
    if node:
        env["PATH"] = os.path.dirname(node) + os.pathsep + env["PATH"]
    require(cli and subprocess.run([cli, "--version"], env=env, capture_output=True, check=True,
                                   timeout=15).stdout.strip() == VERSION.encode(), VERSION)
    return cli


def model_catalog(cli, env, *, bundled, cwd=None):
    args = [cli, "debug", "models"]
    if bundled:
        args.append("--bundled")
    catalog = subprocess.run(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, check=True, timeout=15)
    return json.loads(catalog.stdout)["models"]


def command(cli, work, port, env, session, device, chatgpt=True):
    # Take only the pinned model, with no shell, file editing or deferred tools.
    catalog = model_catalog(cli, env, bundled=True, cwd=work)
    model, = [m for m in catalog if m["slug"] == session.model]
    model.update(shell_type="disabled", apply_patch_tool_type=None, supports_search_tool=False,
                 experimental_supported_tools=[], use_responses_lite=False)
    model.pop("tool_mode", None)
    model.pop("multi_agent_version", None)
    (work / "catalog.json").write_text(json.dumps({"models": [model]}))
    (work / "schema.json").write_text(json.dumps(session.schema))
    config = {
        "model_catalog_json": str(work / "catalog.json"), "web_search": "disabled",
        "approval_policy": "never", "agents.enabled": False, "project_doc_max_bytes": 0,
        "model_provider": "mobile", "model_providers.mobile.name": "mobile",
        "model_providers.mobile.base_url": f"http://127.0.0.1:{port}",
        "model_providers.mobile.wire_api": "responses",
        "model_providers.mobile.requires_openai_auth": chatgpt,
        "model_providers.mobile.env_http_headers.X-Mobile-Session": "MOBILE_SESSION",
        "model_providers.mobile.supports_websockets": False,
        "model_providers.mobile.request_max_retries": 0,
        "model_providers.mobile.stream_max_retries": 0,
        "mcp_servers.device.command": "/usr/bin/env",
        "mcp_servers.device.args": ["-i", sys.executable, "-I", "-S", str(device), str(work / "device-input")],
        "mcp_servers.device.required": True,
        "mcp_servers.device.default_tools_approval_mode": "approve",
        "mcp_servers.device.enabled_tools": session.tools,
    }
    args = [cli, "--no-daemon", "exec", "--ephemeral", "--strict-config", "--skip-git-repo-check",
            "--ignore-user-config", "--ignore-rules", "--sandbox", "read-only", "--json",
            "--output-schema", "schema.json", "-m", session.model]
    for key, value in config.items():
        args.extend(["-c", f"{key}={json.dumps(value)}"])
    for feature in DISABLE:
        args.extend(["--disable", feature])
    return args + ["-"]
