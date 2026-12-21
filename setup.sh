#!/usr/bin/env bash
# Run from the testers repo created from this template.
# Setup fills missing secrets and publishes the public key for encrypted results.
set -euo pipefail
set +x  # Never trace pasted credentials.
command -v gh >/dev/null || { echo "Install the GitHub CLI first: https://cli.github.com"; exit 1; }
command -v openssl >/dev/null || { echo "openssl is required"; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "Run: gh auth login"; exit 1; }
if ! REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner) || [ -z "$REPO" ]; then
  echo "Could not determine the testers repository." >&2
  exit 1
fi
echo "Setting up agent testers for $REPO"
if [ "$(gh repo view "$REPO" --json visibility -q .visibility 2>/dev/null)" = PRIVATE ]; then
  echo "Note: $REPO is private. GitHub's runners are only free for public repos: here each macOS minute counts ten times against your Actions minutes."
fi

# gh secret can otherwise target a different remote from gh repo view.
if ! SECRETS=$(gh secret list -R "$REPO" --json name -q '.[].name'); then
  echo "Could not list secrets for $REPO." >&2
  exit 1
fi

DEMO_MODEL=""
HAS_OPENAI=false
if grep -qx OPENAI_API_KEY <<<"$SECRETS"; then
  HAS_OPENAI=true
  echo "OPENAI_API_KEY already set on $REPO"
fi
if grep -qxE 'CLAUDE_CODE_OAUTH_TOKEN|ANTHROPIC_API_KEY' <<<"$SECRETS"; then
  if [ "$HAS_OPENAI" = false ]; then
    echo "Claude is configured. To add Codex, run:"
    echo "  gh secret set OPENAI_API_KEY -R $REPO"
  fi
elif [ "$HAS_OPENAI" = true ]; then
  DEMO_MODEL=" -f model=codex"
else
  echo
  echo "Choose a credential for GitHub Actions"
  echo "  1) a Claude Pro/Max subscription: run 'claude setup-token' in another terminal and paste the token"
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
    NAME=OPENAI_API_KEY PREFIX=sk- KIND="OpenAI API key"
    DEMO_MODEL=" -f model=codex"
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
  if ! printf '%s' "$VALUE" | gh secret set "$NAME" -R "$REPO"; then
    echo "Could not set $NAME on $REPO." >&2
    exit 1
  fi
  unset VALUE
  echo "Secret $NAME set"
fi

if ! grep -qx ARTIFACT_PASSPHRASE <<<"$SECRETS"; then
  if ! openssl rand -hex 32 | gh secret set ARTIFACT_PASSPHRASE -R "$REPO"; then
    echo "Could not set ARTIFACT_PASSPHRASE on $REPO." >&2
    exit 1
  fi
  echo "Secret ARTIFACT_PASSPHRASE set"
fi

if ! BRANCH=$(git symbolic-ref --quiet --short HEAD); then
  echo "Check out a branch before setting up the results key." >&2
  exit 1
fi

# Match the workflow's template fingerprint even on a CRLF checkout.
TEMPLATE_KEY=3852fd09efc2d4fca26e8154e0595b241b82b850ddcc78bbee2961b03fb3a551
FINGERPRINT=""
if [ -s results_public.pem ]; then
  FINGERPRINT=$(tr -d '\r' < results_public.pem | openssl dgst -sha256)
fi
if [[ -n "$FINGERPRINT" && "$FINGERPRINT" != *"$TEMPLATE_KEY" ]]; then
  openssl pkey -pubin -in results_public.pem -noout
  echo "Keeping results_public.pem. Collect reports on the machine that holds the matching private key."
else
  KEYDIR="$HOME/.mobile-agent-testers"
  mkdir -p "$KEYDIR"
  chmod 700 "$KEYDIR"
  PRIV="$KEYDIR/${REPO//\//_}.pem"
  if [ ! -f "$PRIV" ]; then
    (umask 077; openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -out "$PRIV" 2>/dev/null)
    echo "Private key created: $PRIV (keep it safe, never commit it)"
  fi
  openssl pkey -in "$PRIV" -pubout -out results_public.pem
fi

git add -- results_public.pem
diff_status=0
git diff --cached --quiet -- results_public.pem || diff_status=$?
if [ "$diff_status" -gt 1 ]; then
  echo "Could not check the results public key." >&2
  exit 1
fi
if [ "$diff_status" -eq 1 ]; then
  git commit -qm "Add results public key" -- results_public.pem
fi

# Verify the key on the branch used for the demo, including after a failed push.
LOCAL_KEY=$(git rev-parse HEAD:results_public.pem)
KEY_QUERY='query($owner:String!, $name:String!, $expression:String!) {
  repository(owner:$owner, name:$name) { object(expression:$expression) { oid } }
}'
if ! REMOTE_KEY=$(gh api graphql -f "query=$KEY_QUERY" -f "owner=${REPO%/*}" -f "name=${REPO#*/}" \
    -f "expression=refs/heads/$BRANCH:results_public.pem" -q '.data.repository.object.oid // empty'); then
  echo "Could not verify the results public key on $REPO ($BRANCH)." >&2
  exit 1
fi
if [ "$LOCAL_KEY" != "$REMOTE_KEY" ]; then
  REPO_URL=$(gh repo view "$REPO" --json url -q .url)
  [ -n "$REPO_URL" ] || { echo "Could not determine the URL of $REPO." >&2; exit 1; }
  if ! git -c 'credential.helper=!gh auth git-credential' push -q "$REPO_URL" HEAD; then
    echo "Could not push the results public key to $REPO. Push the current branch there before running the demo." >&2
    exit 1
  fi
  echo "Results public key pushed"
fi

echo
echo "Done. Run the demo (2 Android + 2 iOS testers on the demo app, about 20 min):"
printf '  gh workflow run agent-testers.yml -R %s --ref %q%s\n' "$REPO" "$BRANCH" "$DEMO_MODEL"
cat <<MSG
Follow it:
  gh run watch -R $REPO
Then download and decrypt the reports:
  bash scripts/collect.sh \$(gh run list -R $REPO --workflow agent-testers.yml -L 1 --json databaseId -q '.[0].databaseId')
MSG
