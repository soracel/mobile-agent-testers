# Privacy

mobile-agent-testers has no server, analytics or account of its own. GitHub
hosts your workflow, and the model provider processes data during a persona run.

## What the model receives

The tester sends the selected model screenshots, visible text and accessibility
labels, the persona, device details, the brief and any bug report. Screenshots
can include what you type. Use test accounts and synthetic data. Artifact
encryption protects saved results after the model has seen the screen.

- Claude Code uses your Claude subscription or Anthropic API key. If you
  configure an Anthropic-compatible endpoint, that provider receives the data.
- In GitHub Actions with `model=codex:<model-id>`, OpenAI receives the data and bills usage to
  the API account associated with the `OPENAI_API_KEY` repository secret.
  [API billing is separate from ChatGPT](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform).
  Never upload your personal ChatGPT login cache or paste credentials into
  workflow inputs, briefs or bug reports.
- A [local Android or iOS run](docs/local.md) sends test content to OpenAI using
  your saved ChatGPT sign-in. It refuses API credentials. Results stay in
  plaintext under `runs/` with no artifact upload or summary webhook.
  Keep the combined summary, build logs and per-persona evidence private.
  Custom builds run as your Mac user in temporary project copies that
  include uncommitted files. Only run trusted commands. They can access
  files outside the copy and contact their own services.
  Analytics blocking is off by default. Android applies `--block-hosts` inside
  the disposable emulator. iOS verifies existing blocks through the Mac's
  resolver before launch. The launcher leaves the Mac's DNS and firewall
  unchanged and skips Mac crash reports.

All hosted Codex missions use a restricted device server. Bug reports and
screen text are untrusted data. A custom brief can change the task while
the runner controls device permissions and report paths. The runner sends
the API key only to OpenAI for authentication. The app build, emulator,
Simulator, Codex CLI and device tools receive no OpenAI key. Both platforms
boot their devices before the workflow makes the selected model credential
available to the tester.

Each Codex tester defaults to 40 device actions and 20 minutes. Public status
lines and job summaries show counts and failure reasons. Keep dispatch inputs
free of sensitive data because inputs and workflow logs can be public.

## Results and local tools

- The plugin is one skill: instructions that Claude Code follows on your
  machine.
- The workflow encrypts reports, screenshots, logs and app builds before
  uploading them as GitHub Actions artifacts. Setup commits only the public
  results key. Keep the private key in `~/.mobile-agent-testers/` safe.
  `scripts/collect.sh` decrypts reports and screenshots into `runs/<run-id>/`
  on your machine. Keep these plaintext files private.
- Codex events, device logs, typed text and partial screenshots can contain
  sensitive data even after a timeout. They stay with the encrypted results
  for 14 days. [Collect and inspect incomplete runs](docs/configuration.md#collect-and-recover)
  before retrying. A green workflow can include incomplete persona runs.
- Analytics hosts listed in `block_hosts` are blocked inside the test phones.
- On your machine, `collect.sh` calls no model by default. Only with
  `SUMMARY_GROUPING=1` does it send the report titles, screens and severities
  to Claude through your own Claude Code login, to group duplicate reports.
- Only when you set `SUMMARY_WEBHOOK_URL` on your machine does `collect.sh`
  post a short summary (counts, the top bug titles and the personas that hit
  them, no screenshot) to that Slack or Discord webhook. Nothing is posted from
  the workflow.
- `scripts/merge_screens.py` runs only when you start it. It sends the titles
  and element names of the map's cards, with the testers' languages and devices,
  to Claude through your own Claude Code login. No screenshot is sent.
- `scripts/draft_issues.py` runs only on your machine after decryption. It
  previews draft issues without network calls by default, and runs
  `gh issue create` only when you pass `--create --repo OWNER/REPO` and confirm.

Questions: open an issue at
https://github.com/pierridotite/mobile-agent-testers/issues
