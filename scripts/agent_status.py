"""Says how a persona run ended, without printing anything it wrote.

The workflow's logs are public. Only fixed statuses, counters and recovery
guidance can be printed. Codex records its outcome in agent-output.json.
Only the legacy Claude reader looks for provider errors in agent-errors.txt.

On GitHub Actions (GITHUB_ACTIONS=true) it adds an annotation for each problem,
shown on the run page, and one row to the job summary. Elsewhere, like in
scripts/collect.sh, it prints one plain line.
Usage: python3 scripts/agent_status.py <agent-output.json> <agent-errors.txt> <persona>"""
import json, os, re, sys
from pathlib import Path
from typing import NamedTuple, Optional

from codex_runner.reports import read_findings

# (status, regex on the agent's final message and its stderr), first match wins
PATTERNS = [
    ("usage_limit", r"hit your (?:[\w-]+ )?limit|usage limit|limit reached|weekly limit"),
    ("auth", r"invalid api key|authentication_error|oauth token|please run /login|api error: 401|"
             r"invalid bearer token|not logged in"),
    ("credit", r"credit balance is too low|insufficient[_ ](?:credit|balance|quota)|billing"),
    ("rate_limit", r"rate_limit_error|api error: 429|too many requests"),
    ("overloaded", r"overloaded_error|api error: 529|overloaded"),
]
PROBLEMS = {
    "incomplete": ("warning", "incomplete", "Check the saved Codex events and device diagnostics."),
    "codex_auth": ("warning", "incomplete (authentication rejected)",
                   "Check the OpenAI credentials. In Actions, update OPENAI_API_KEY."),
    "codex_model_unavailable": ("warning", "incomplete (model unavailable)",
                                "Select an image-capable Codex model available to this account."),
    "codex_quota": ("warning", "incomplete (quota exhausted)",
                    "Check the account's usage limits and billing before retrying."),
    "codex_rate_limit": ("warning", "incomplete (rate limited)",
                         "Retry later or run fewer personas at once."),
    "codex_timeout": ("warning", "incomplete (timed out)",
                      "Check the saved diagnostics and the persona time limit before retrying."),
    "codex_error": ("warning", "incomplete (runtime error)",
                    "Check the saved Codex events and device diagnostics."),
    "codex_coordinates": ("warning", "incomplete (coordinates outside the screen)",
                          "The proposed gesture was blocked. Check the last saved screenshot."),
    "codex_repeat_screen": ("warning", "incomplete (repeated initial screen request)",
                            "Every device action already returns a fresh screen."),
    "codex_device_action": ("warning", "incomplete (device action rejected)",
                            "The proposed action was not permitted and was never sent to the device."),
    "codex_observation": ("warning", "incomplete (device observation lost)",
                          "Check the last screenshot and device diagnostics. A gesture may already have run."),
    "usage_limit": ("warning", "stopped on a Claude usage limit",
                    "Your plan's usage limit was reached. Wait for the reset, then run fewer personas at once "
                    "(android_personas, ios_personas)."),
    "auth": ("error", "could not sign in to the model API",
             "The token or key was refused. Set it again with: gh secret set {secret}"),
    "credit": ("error", "found no API credit",
               "The API account has no credit left. Add some, or use a Claude subscription token: "
               "gh secret set CLAUDE_CODE_OAUTH_TOKEN (token from claude setup-token)."),
    "rate_limit": ("warning", "hit the API rate limit",
                   "Requests were refused for too long (429). Run fewer personas at once."),
    "overloaded": ("warning", "stopped because the model API was overloaded",
                   "The API answered 529 for too long. Run it again later."),
    "no_output": ("error", "produced no output",
                  "Claude Code wrote no result: see results/agent-errors.txt in the decrypted results."),
    "error": ("warning", "stopped on an error",
              "See results/agent-output.json in the decrypted results."),
}


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


TOKEN_COUNTS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                "output_tokens", "reasoning_output_tokens", "total_tokens")


def token_usage(usage):
    if not isinstance(usage, dict):
        return {}
    return {key: usage[key] for key in TOKEN_COUNTS if type(usage.get(key)) is int and usage[key] >= 0}


def codex_status(data):
    details = token_usage(data.get("usage"))
    if type(data.get("actions")) is int and data["actions"] >= 0:
        details["actions"] = data["actions"]
    code = data.get("exit_status")
    if (data.get("status") == "complete" and type(code) is int and code == 0
            and data.get("terminal_event", "turn.completed") == "turn.completed" and not data.get("reason")):
        return "finished", details
    problem = "codex_" + str(data.get("reason"))
    return (problem if problem in PROBLEMS else "incomplete"), details


class CodexResult(NamedTuple):
    persona: str
    findings: Optional[dict]
    outcome: tuple[str, dict]


def collected_codex(root, record):
    if not isinstance(record, dict) or record.get("agent") != "codex":
        if isinstance(record, dict) and (record.get("type") == "result" or "subtype" in record):
            return None
        # A lost status file must not send a Codex transcript through the Claude reader.
        if (root / "agent-events.jsonl").is_file():
            return CodexResult(root.parent.name, None, ("incomplete", {}))
        return None
    persona = record.get("persona", root.parent.name)
    if not isinstance(persona, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", persona):
        persona = root.parent.name
    status, details = codex_status(record)
    findings = None
    if status == "finished":
        findings = read_findings(root / persona, record.get("mission"), details.get("actions"))
        if findings is None:
            status = "incomplete"
    return CodexResult(persona, findings, (status, details))


def parse_output(raw):
    try:
        data = json.loads(raw) if raw else None
    except ValueError:
        return None
    if isinstance(data, list):   # some versions print every message: the result comes last
        return next((m for m in reversed(data) if isinstance(m, dict) and m.get("type") == "result"), None)
    return data


def classify(output_path, errors_path):
    """Return the outcome and counters in the units reported by this agent CLI."""
    raw = read(output_path).strip()
    data = parse_output(raw)
    details = {}
    root = Path(output_path).parent
    if root.name == "results":
        result = collected_codex(root, data)
        if result:
            return result.outcome
    elif isinstance(data, dict) and data.get("agent") == "codex":
        return codex_status(data)
    if isinstance(data, dict):
        for key in ("num_turns", "total_cost_usd"):
            if isinstance(data.get(key), (int, float)) and not isinstance(data.get(key), bool):
                details[key] = data[key]
        if data.get("subtype") == "success" and not data.get("is_error"):
            return "finished", details
        if data.get("subtype") == "error_max_turns":
            return "max_turns", details
    text = ((data.get("result") or "") if isinstance(data, dict) else raw) + "\n" + read(errors_path)
    for status, pattern in PATTERNS:
        if re.search(pattern, str(text), re.I):
            return status, details
    if not isinstance(data, dict):
        return "no_output", details
    return "error", details


def describe(status, details):
    parts = []
    if "actions" in details:
        parts.append(f"{details['actions']} action" + ("" if details["actions"] == 1 else "s"))
    for key in TOKEN_COUNTS:
        if key in details:
            parts.append(f"{details[key]} {key.replace('_', ' ')}")
    if "num_turns" in details:
        parts.append(f"{details['num_turns']} turns")
    if "total_cost_usd" in details:
        parts.append(f"${details['total_cost_usd']:.2f}")
    label = {"finished": "finished", "max_turns": "used all its turns"}.get(status) or PROBLEMS[status][1]
    return label + (f" ({', '.join(parts)})" if parts else "")


def secret_name():
    if os.environ.get("LLM_BASE_URL"):
        return "LLM_API_KEY"
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("USE_ANTHROPIC_API_KEY") == "true":
        return "ANTHROPIC_API_KEY"
    return "CLAUDE_CODE_OAUTH_TOKEN (token from claude setup-token)"


def publish(persona, status, details, *, runner=False):
    persona = re.sub(r"[^\w.-]", "", persona) or "agent"
    line = f"{persona}: {describe(status, details)}"
    if not runner and os.environ.get("GITHUB_ACTIONS") != "true":
        print(("WARNING: " if status in PROBLEMS else "") + line)
        return status
    if status in PROBLEMS:
        level, title, hint = PROBLEMS[status]
        print(f"::{level} title={persona} {title}::{hint.format(secret=secret_name())}")
    else:
        print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"Agent {line}\n")
    return status


def main(argv):
    if len(argv) != 4:
        sys.exit(__doc__)
    return publish(argv[3], *classify(argv[1], argv[2]))


if __name__ == "__main__":
    main(sys.argv)
