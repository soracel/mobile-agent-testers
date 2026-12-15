# shellcheck shell=bash
# Source only when a persona run needs an agent. A bad provider configuration
# stops the job, while a CLI failure still leaves diagnostics for collection.
if [ "${AGENT:-}" != codex ]; then
  source scripts/llm_env.sh || return 1
fi

run_mobile_agent() {
  if [ "${AGENT:-}" = codex ]; then
    OPENAI_API_KEY="$MISSION_KEY" python3 scripts/codex_runner/run.py "$SETTINGS" >&3
    return $?
  fi
  local prompt=$1 device_tools=$2 allowed code
  local model=${3:-${MODEL:-sonnet}} turns=${4:-400}
  # App text is untrusted. Limit reads to the files named in the briefs
  # (.git/config can hold a token), and keep writes under results/.
  allowed="$device_tools,Bash(sleep:*),Bash(ls:*),Bash(mkdir:*),Read(AGENT_BRIEF.md),Read(briefs/**),Read(personas.json),Read(bug_report.md),Read(results/**),Write(./results/**),Edit(./results/**)"
  claude -p "$prompt" --model "$model" --max-turns "$turns" --output-format json \
    --tools "$AGENT_TOOLS" --allowedTools "$allowed" \
    > results/agent-output.json 2> results/agent-errors.txt
  code=$?
  python3 scripts/agent_status.py results/agent-output.json results/agent-errors.txt "$PERSONA" || true
  return "$code"
}
