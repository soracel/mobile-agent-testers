"""Offline stand-in for the ECR CLI and Maestro, invoked as node <cli> <command> <trace>."""
import json
import os
from pathlib import Path
import sys

command, path = sys.argv[2:4]
trace = json.loads(Path(path).read_text())
assert trace["schema"] == "ecr.trace/0"
assert not any(os.getenv(name) for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
                                            "LLM_API_KEY", "CODEX_API_KEY", "REPLAY_PARAMS"))
print(command, trace["id"])
if command == "replay":
    for step in trace["steps"]:
        action = step["action"]
        print(action["kind"])
        if action["kind"] == "inputText":
            value = os.environ["ECR_PARAM_" + action["text"]["param"]]
            assert value not in Path(path).read_text() and value not in str(sys.argv)
            print(value, file=sys.stderr)  # tool diagnostics must stay private
    if "--report" in sys.argv:
        report = Path(sys.argv[sys.argv.index("--report") + 1])
        report.write_text(json.dumps({"traces": [{"recorded": "pass", "replays": [
            {"outcome": "pass", "durationMs": 1500, "divergences": []}]}]}))
    else:
        print(f"pass  {trace['id']} (maestro, 1500 ms)")
