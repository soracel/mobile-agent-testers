#!/usr/bin/env bash
# One-time setup of a testers repo (run it from the repo you created from this template):
#  1. creates the key pair that encrypts results (private half stays on this machine)
#  2. sets the ARTIFACT_PASSPHRASE secret
#  3. stores a Claude credential or OpenAI API key as a secret
#  4. commits and pushes the public key
set -euo pipefail
set +x  # Never trace pasted credentials.
command -v gh >/dev/null || { echo "Install the GitHub CLI first: https://cli.github.com"; exit 1; }
command -v openssl >/dev/null || { echo "openssl is required"; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Run: gh auth login"; exit 1; }
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
echo "Setting up agent testers for $REPO"
if [ "$(gh repo view --json visibility -q .visibility 2>/dev/null)" = PRIVATE ]; then
  echo "Note: $REPO is private. GitHub's runners are only free for public repos: here each macOS minute counts ten times against your Actions minutes."
fi

# gh secret can otherwise target a different remote from gh repo view.
SECRETS=$(gh secret list -R "$REPO" --json name -q '.[].name')

KEYDIR="$HOME/.mobile-agent-testers"; mkdir -p "$KEYDIR"; chmod 700 "$KEYDIR"
PRIV="$KEYDIR/${REPO//\//_}.pem"
if [ ! -f "$PRIV" ]; then
  # Match the workflow's template fingerprint even on a CRLF checkout.
  TEMPLATE_KEY=3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551
  FINGERPRINT=""
  if [ -s results_public.pem ] && grep -qx ARTIFACT_PASSPHRASE <<<"$SECRETS"; then
    FINGERPRINT=$(tr -d '\r' < results_public.pem | openssl dgst -sha256)
  fi
  if [[ -n "$FINGERPRINT" && "$FINGERPRINT" != *"$TEMPLATE_KEY" ]]; then
    echo "Keeping results_public.pem. Collect reports on the machine that holds the private key."
  else
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$PRIV" 2>/dev/null
    chmod 600 "$PRIV"
    echo "Private key created: $PRIV (keep it safe, never commit it)"
  fi
fi

if ! grep -qx ARTIFACT_PASSPHRASE <<<"$SECRETS"; then
  openssl rand -hex 32 | gh secret set ARTIFACT_PASSPHRASE -R "$REPO"
  echo "Secret ARTIFACT_PASSPHRASE set"
fi
HAS_OPENAI=false
if grep -qx OPENAI_API_KEY <<<"$SECRETS"; then
  HAS_OPENAI=true
  echo "OPENAI_API_KEY already set on $REPO"
elif grep -qxE 'CLAUDE_CODE_OAUTH_TOKEN|ANTHROPIC_API_KEY' <<<"$SECRETS"; then
  echo "Claude is configured. Add Codex separately to keep your results key."
  echo "  gh secret set OPENAI_API_KEY -R $REPO"
else
  echo
  echo "Choose a credential for GitHub Actions"
  echo "  1) a Claude Pro/Max subscription (run 'claude setup-token' in another terminal)"
  echo "  2) an Anthropic API key (pay per token)"
  echo "  3) an OpenAI API key for Codex (API usage billed separately from ChatGPT)"
  CHOICE=""
  until [[ "$CHOICE" = [123] ]]; do read -rp "Choose 1, 2 or 3: " CHOICE; done
  if [ "$CHOICE" = 1 ]; then
    NAME=CLAUDE_CODE_OAUTH_TOKEN PREFIX=sk-ant-oat KIND="token from claude setup-token"
    command -v claude >/dev/null || echo "Claude Code is not installed here: npm install -g @anthropic-ai/claude-code, then claude setup-token"
  elif [ "$CHOICE" = 2 ]; then
    NAME=ANTHROPIC_API_KEY PREFIX=sk-ant-api KIND="Anthropic API key"
  else
    NAME=OPENAI_API_KEY PREFIX=sk- KIND="OpenAI API key" HAS_OPENAI=true
  fi
  while :; do
    read -rsp "Paste it (hidden): " VALUE; echo
    VALUE=$(printf '%s' "$VALUE" | tr -d '[:space:]')
    if [ -z "$VALUE" ]; then echo "Nothing pasted, try again."; continue; fi
    case "$VALUE" in "$PREFIX"*) ;; *) echo "Warning: it does not start with $PREFIX, like a $KIND does." ;; esac
    if [ "$CHOICE" = 2 ] && command -v curl >/dev/null; then
      # free endpoint, no tokens used; the key goes through stdin, not the command line
      STATUS=$(printf 'x-api-key: %s\nanthropic-version: 2023-06-01\n' "$VALUE" |
        curl -s -m 15 -o /dev/null -w '%{http_code}' -H @- https://api.anthropic.com/v1/models || true)
      if [ "$STATUS" = 401 ] || [ "$STATUS" = 403 ]; then echo "Anthropic refused this key ($STATUS): paste another one."; continue; fi
      [ "$STATUS" = 200 ] && echo "Key checked with Anthropic."
    fi
    break
  done
  printf '%s' "$VALUE" | gh secret set "$NAME" -R "$REPO"
  unset VALUE
  echo "Secret $NAME set"
fi

if [ -f "$PRIV" ]; then
  openssl pkey -in "$PRIV" -pubout -out results_public.pem
  git add -- results_public.pem
  if ! git diff --cached --quiet -- results_public.pem; then
    git commit -qm "Add results public key" -- results_public.pem
    git push -q
    echo "Public key committed and pushed"
  fi
fi
echo
if [ "$HAS_OPENAI" = true ]; then
  echo "Done. Once your workflow supports Codex, replace <model-id> with an OpenAI model ID."
  echo "  gh workflow run agent-testers.yml -f 'model=codex:<model-id>'"
else
  echo "Done. Run the demo (2 Android + 2 iOS testers on the demo app, about 20 min):"
  echo "  gh workflow run agent-testers.yml"
fi
cat <<MSG
Follow it:
  gh run watch
Then download and decrypt the reports:
  bash scripts/collect.sh \$(gh run list --workflow agent-testers.yml -L 1 --json databaseId -q '.[0].databaseId')
MSG
