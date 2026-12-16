"""Resolve the workflow's model input once and write fields for GITHUB_OUTPUT."""
import json
import os
import re
from pathlib import Path

from codex_runner.briefs import UNSUPPORTED, select_brief
from codex_runner.limits import budgets
from codex_runner.session import RestrictionError

model = os.environ.get("MODEL") or "sonnet"
mapping = os.environ.get("MAP", "none")
replay = os.environ.get("REPLAY_TRACES", "")
# Forward only the first digit and the optional public flag understood by Android.
requested_repair = os.environ.get("REPAIR", "")
attempts = re.search("[0-9]", requested_repair)
repair = ""
if replay and attempts and attempts[0] != "0":
    repair = attempts[0] + (", public" if "public" in requested_repair else "")

has_web = os.environ.get("HAS_WEB") == "true"
agent = "claude"
if model == "codex" or model.startswith("codex:"):
    model = model.partition(":")[2]
    if not model.strip():
        raise SystemExit("::error::Set model to codex:<model-id> with a nonblank model ID.")
    if os.environ.get("LLM_BASE_URL"):
        raise SystemExit("::error::Codex does not use Anthropic-compatible endpoints. Please clear llm_base_url.")
    if has_web:
        raise SystemExit("::error::Codex supports Android and iOS only. Please set web_personas to none.")
    if mapping in ("robot+agent", "robot+haiku"):
        raise SystemExit("::error::Codex cannot assist mapping. Please set map to none, robot or changes.")
    brief = Path(os.environ.get("BRIEF", "AGENT_BRIEF.md"))
    if brief.name in UNSUPPORTED:
        raise SystemExit("::error::Codex cannot use mapping or repair briefs. Please change brief to AGENT_BRIEF.md.")
    if repair:
        raise SystemExit("::error::Codex cannot repair replays. Please clear repair to replay without a model.")
    agent = "codex"

if has_web and not os.environ.get("WEB_URL", "").startswith(("https://", "http://")):
    raise SystemExit("::error::web_personas needs web_url (https://...)")

# Android replays take precedence over mapping. Other platforms always run an agent.
model_free = not repair if replay else mapping in ("robot", "changes")
if agent == "codex" and (not model_free or os.environ.get("HAS_IOS") == "true"):
    try:
        selected = select_brief(brief)
    except RestrictionError as error:
        raise SystemExit(f"::error::Check {error}.")
    has_report = os.environ.get("HAS_BUG_REPORT") == "true"
    if has_report and selected.mission not in ("explore", "reproduce"):
        raise SystemExit("::error::Use briefs/reproduce.md or clear bug_report for this brief.")
    if not has_report and selected.mission == "reproduce":
        raise SystemExit("::error::Provide bug_report for reproduction or change brief to AGENT_BRIEF.md.")
    errors: list[str] = []
    actions, minutes = budgets(errors, hosted=True)
    if errors:
        raise SystemExit("\n".join("::error::" + message for message in errors))
    print(f"max_actions={actions}")
    print(f"timeout_minutes={minutes}")
print("agent=" + agent)
print("android_agent=" + ("none" if model_free else agent))
print("repair=" + repair)
# Encode arbitrary IDs on one line so they cannot introduce another output.
print("model_json=" + json.dumps(model))
