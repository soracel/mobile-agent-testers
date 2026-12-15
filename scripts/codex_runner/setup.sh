# shellcheck shell=bash
# The workflow passes the planned agent and model separately. Direct callers
# can also supply the model input as written, e.g. MODEL=codex:gpt-5.5.
if [ "$1" = ios ] || { [ "${MAP:-none}" = none ] && [ -z "${REPLAY_TRACES:-}" ]; }; then
  case "${MODEL:-}" in
    codex|codex:*) AGENT=codex; export MODEL="${MODEL#codex:}" ;;
  esac
fi
if [ "${AGENT:-}" = codex ]; then
  export MOBILE_PLATFORM="$1"
  umask 077
  unset MISSION_KEY
  # Consumed by scripts/mobile_agent.sh. Never export it to setup or device tools.
  # shellcheck disable=SC2034
  MISSION_KEY=${OPENAI_API_KEY:-}
  unset OPENAI_API_KEY CODEX_API_KEY CODEX_ACCESS_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN LLM_API_KEY
  if [ "${MAP:-none}" != none ] || [ -n "${REPLAY_TRACES:-}${LLM_BASE_URL:-}" ] || [[ ! "$PERSONA" =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "::error::Codex requires a mobile exploration without a provider override"; exit 1
  fi
  # Keep all setup and device diagnostics private. Only the runner reports
  # status on the original stdout.
  mkdir -p results || exit 1
  exec 3>&1 >results/device.log 2>&1 || exit 1
  trap 'echo "::error::Mobile setup failed. Check device diagnostics." >&3' EXIT
fi

# Claude's existing setup is best effort. A restricted exploration must not
# report on stale settings or a previously installed app after a failure.
setup_failed() {
  if [ "${AGENT:-}" = codex ]; then exit 1; fi
}
