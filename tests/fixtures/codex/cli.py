"""Stand-in for the pinned CLI. Use its configured Responses endpoint and real MCP process."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen

home = Path.home()
if sys.argv[1:] == ["login", "status"]:
    assert Path(os.environ["CODEX_HOME"]) == home / "login"
    print("Logged in using ChatGPT", file=sys.stderr)
    sys.exit()
if "--version" in sys.argv:
    print("codex-cli 0.177.1")
    sys.exit()
if "debug" in sys.argv:
    models = ["gpt-6.2-sol"]
    if "--bundled" in sys.argv:
        models.append("gpt-5.5")
    else:
        assert Path(os.environ["CODEX_HOME"]) == home / "login"
    print(json.dumps({"models": [{"slug": slug, "input_modalities": ["text", "image"]} for slug in models]}))
    sys.exit()

print("private CLI diagnostic: Invalid API key", file=sys.stderr)
assert "private-key" not in str(sys.argv) + str(os.environ)
assert "--sandbox" in sys.argv and "read-only" in sys.argv and "--ignore-user-config" in sys.argv
model = sys.argv[sys.argv.index("-m") + 1]
with (home / "sessions").open("a") as log:
    print(model, file=log)
prompt = sys.stdin.read()
config = {}
for i, arg in enumerate(sys.argv):
    if arg == "-c":
        key, value = sys.argv[i + 1].split("=", 1)
        config[key] = json.loads(value)
provider = "model_providers." + config["model_provider"] + "."
headers = {k.split(".")[-1]: os.environ[v] for k, v in config.items()
           if k.startswith(provider + "env_http_headers.")}
if config[provider + "requires_openai_auth"]:
    assert Path(os.environ["CODEX_HOME"]) == home / "login"
    headers["Authorization"] = "Bearer private-saved-login"
assert config["mcp_servers.device.required"]
server = subprocess.Popen([config["mcp_servers.device.command"], *config["mcp_servers.device.args"]],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def rpc(method, **params):
    assert server.stdin is not None and server.stdout is not None
    print(json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=params)), file=server.stdin, flush=True)
    line = server.stdout.readline()
    if not line:
        raise EOFError("Transport closed")
    return json.loads(line)["result"]


def emit(kind, **fields):
    print(json.dumps(dict(type=kind, **fields)), flush=True)


rpc("initialize", protocolVersion="2025-06-18")
# The pinned CLI normalizes hyphens before advertising MCP tools to the model.
tools = [dict(type="function", name=t["name"].replace("-", "_"), parameters=t["inputSchema"])
         for t in rpc("tools/list")["tools"]]
namespace = dict(type="namespace", name="mcp__device", tools=tools)
emit("thread.started")
emit("turn.started")
inputs = []
plan = json.loads((home / "plan.json").read_text())
probes = plan.get("probes", {})
cli = plan.get("cli", {})
while True:
    for name, args in probes.get(str(len(inputs)), []):
        assert rpc("tools/call", name=name, arguments=args).get("isError")
    payload = dict(model=model, tools=[namespace, dict(type="function", name="read_mcp_resource")], input=inputs)
    request = Request(config[provider + "base_url"] + "/responses", json.dumps(payload).encode(), headers)
    with urlopen(request, timeout=10) as response:
        events = [json.loads(line[6:]) for line in response if line.startswith(b"data: ")]
    item, = [event["item"] for event in events if event["type"] == "response.output_item.done"]
    if item["type"] == "message":
        emit("item.completed", item=dict(type="agent_message", text=item["content"][0]["text"]))
        if cli.get("timeout"):
            import signal, time
            os.kill(os.getppid(), signal.SIGALRM)
            time.sleep(3)
        print(json.dumps(cli.get("terminal", dict(type="turn.completed", usage={"input_tokens": 12}))), flush=True)
        break
    args = json.loads(item["arguments"])
    call = dict(type="mcp_tool_call", server="device", tool=item["name"], arguments=args)
    emit("item.started", item=dict(call, status="in_progress"))
    if item["name"] == cli.get("stop_before"):
        sys.exit(1)
    try:
        reply = rpc("tools/call", name=item["name"], arguments=args)
    except EOFError:
        # The pinned CLI reports a closed MCP transport to the gate as a
        # failed tool result, without a replacement observation.
        emit("item.completed", item=dict(call, status="failed", error={"message": "Transport closed"}))
        inputs.append(dict(type="function_call_output", call_id=item["call_id"], output="Transport closed"))
        continue
    text, image = reply["content"]
    output = [dict(type="input_text", text=text["text"]),
              dict(type="input_image", image_url="data:image/png;base64," + image["data"])]
    if cli.get("replace_after_screen"):
        (Path((home / "avds").read_text().strip()) / "name").write_text("other-emulator\n")
    if cli.get("interrupt_after_screen"):
        import signal, time
        (home / "cli.pid").write_text(str(os.getpid()))
        os.kill(os.getppid(), signal.SIGTERM)
        time.sleep(10)
    inputs.append(dict(type="function_call_output", call_id=item["call_id"], output=output))
    emit("item.completed", item=dict(call, status="completed"))
assert server.stdin is not None
server.stdin.close()
server.wait()
if cli.get("exit_status"):
    sys.exit(cli["exit_status"])
