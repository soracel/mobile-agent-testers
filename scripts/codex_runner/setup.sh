# shellcheck shell=bash
# Keep model secrets in the shell only, including during device setup.
export -n OPENAI_API_KEY ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN CLAUDE_CODE_OAUTH_TOKEN LLM_API_KEY
unset CODEX_API_KEY CODEX_ACCESS_TOKEN
# Android Actions boots the emulator in a third-party action. Consume the
# private handoff before any device commands, without sourcing secret text.
if [ "$1" = android ] && [ "${READ_MOBILE_AUTH:-}" = true ]; then
  {
    IFS= read -r -d '' OPENAI_API_KEY &&
    IFS= read -r -d '' CLAUDE_CODE_OAUTH_TOKEN &&
    IFS= read -r -d '' ANTHROPIC_API_KEY &&
    IFS= read -r -d '' LLM_API_KEY
  } < "$RUNNER_TEMP/mobile.auth" || { echo "::error::Missing tester credentials"; exit 1; }
  rm -f "$RUNNER_TEMP/mobile.auth" || exit 1
fi

# The workflow passes the planned agent and model separately. Direct callers
# can also supply the model input as written, e.g. MODEL=codex:gpt-5.5.
if [ -z "${AGENT:-}" ] && { [ "$1" = ios ] || { [ "${MAP:-none}" = none ] && [ -z "${REPLAY_TRACES:-}" ]; }; }; then
  case "${MODEL:-}" in
    codex|codex:*) AGENT=codex; export MODEL="${MODEL#codex:}" ;;
  esac
fi
if [ "${AGENT:-}" = codex ]; then
  export MOBILE_PLATFORM="$1"
  umask 077
  if [[ ! "${OPENAI_API_KEY:-}" =~ [^[:space:]] ]]; then
    echo "::error::Set the OPENAI_API_KEY secret for Codex"; exit 1
  fi
  if [ "${MAP:-none}" != none ] || [ -n "${REPLAY_TRACES:-}${LLM_BASE_URL:-}" ] || [[ ! "$PERSONA" =~ ^[a-zA-Z0-9_-]+$ ]]; then
    echo "::error::Codex requires a mobile exploration without a provider override"; exit 1
  fi
  # Keep all setup and device diagnostics private. Only the runner reports
  # status on the original stdout.
  mkdir -p results || exit 1
  exec 3>&1 >results/device.log 2>&1 || exit 1
  trap 'echo "::error::Mobile setup failed. Check device diagnostics." >&3' EXIT
elif [ "${AGENT:-}" = claude ] && [ "${GITHUB_ACTIONS:-}" = true ] && [ -z "${LLM_BASE_URL:-}" ] &&
     [[ ! "${ANTHROPIC_API_KEY:-}${CLAUDE_CODE_OAUTH_TOKEN:-}" =~ [^[:space:]] ]]; then
  echo "::error::Set CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY for Claude Code"; exit 1
fi

# Claude's existing setup is best effort. A restricted exploration must not
# report on stale settings or a previously installed app after a failure.
setup_failed() {
  if [ "${AGENT:-}" = codex ]; then exit 1; fi
}
