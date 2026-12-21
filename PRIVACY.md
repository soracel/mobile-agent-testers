# Privacy

mobile-agent-testers collects no data. There is no server, no analytics and no
account.

- The plugin is one skill: instructions that Claude Code follows on your
  machine.
- The workflow runs in your own GitHub repository on GitHub Actions. The
  selected model provider receives the persona, brief, screenshots and visible
  text during a run. Use test accounts and synthetic data.
- Hosted Codex uses the repository's `OPENAI_API_KEY` secret and bills that
  OpenAI API account separately from local Codex sign-in with ChatGPT.
  [OpenAI billing guidance](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform).
- Test results (reports, screenshots, logs, app builds) are encrypted with your
  public key before upload. Only you hold the private key.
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
