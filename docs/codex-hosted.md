# Hosted Codex release checks

[Issue #12](https://github.com/soracel/mobile-agent-testers/issues/12) covers the
[Tiny Todo](../demo-app) Expo demo in GitHub Actions.

**Release verification remains open.** The 16 December Android run reached
the app and reported exhausted API quota before the first observation.
GitHub could not allocate a macOS runner for iOS. Neither platform has a
completed hosted persona run.

## GitHub Actions on 16 December 2026

[Run 49775615228](https://github.com/soracel/mobile-agent-testers/actions/runs/49775615228)
used [commit 3e5d752](https://github.com/soracel/mobile-agent-testers/commit/3e5d752bbe3813497efc49d7ae0323ff33546ae3).
The public key on the branch matched the collection machine's private key.
The only repository secrets were `OPENAI_API_KEY` and `ARTIFACT_PASSPHRASE`.
The dispatch selected `codex:gpt-6.2-sol`, the default 40 actions and 20 minutes
per persona, and one Android replay.

| Job | Observed outcome |
| --- | --- |
| [Android build](https://github.com/soracel/mobile-agent-testers/actions/runs/49775615228/job/153345492660) | Expo built the APK. The two ZIPs contained one encrypted APK, one encrypted build log and its wrapped key. |
| [Anna](https://github.com/soracel/mobile-agent-testers/actions/runs/49775615228/job/153348970418) | The Nexus 5 API 30 emulator exited during boot after CLI installation. No model session or replay started. The results ZIP contained only the encrypted archive and wrapped key. Decryption recovered just the reproduction input. |
| [iOS build](https://github.com/soracel/mobile-agent-testers/actions/runs/49775615228/job/153345492633) | GitHub cancelled the first attempt after 15 minutes waiting for a hosted macOS runner. At 08:27 UTC on 17 December, the retry was still queued with no new job. No Simulator started. |

### Android retries

The first job discarded the emulator log. A [superseded build](https://github.com/soracel/mobile-agent-testers/actions/runs/49778923942)
was cancelled before a tester started. Both retries below used `ios_personas=none`.

- [Run 49779085942](https://github.com/soracel/mobile-agent-testers/actions/runs/49779085942)
  at [683c2de](https://github.com/soracel/mobile-agent-testers/commit/683c2de49b97116b20f88f4a1f57eea8ed4fbbf9)
  switched to [direct SwiftShader rendering](https://developer.android.com/studio/run/emulator-acceleration)
  and saved the boot failure privately. Decrypting the results showed that
  emulator 37.3.10 could not find the virtual device definition. The model
  and replay never started.
- [Run 49780243919](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919)
  at [fe67a89](https://github.com/soracel/mobile-agent-testers/commit/fe67a89df13376bb7f559a447d7c1497964344d6)
  gave the SDK tools and emulator a shared [`ANDROID_AVD_HOME`](https://developer.android.com/tools/variables)
  and checked for `tester.ini` before launch.

### What the first successful Android boot established

- [x] [Anna's job](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919/job/153363085010)
  installed Codex CLI 0.177.1 and booted the Nexus 5 profile on API 30.
  The runner applied en-GB, light theme and 1.3 font scale, installed Tiny
  Todo and passed its foreground check. Visual confirmation of the settings
  still requires screenshots.
- [x] The [job summary](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919#summary-153363085010),
  local collector and private summary agreed on `anna: incomplete (quota exhausted) (0 actions)`.
  The decrypted status named `gpt-6.2-sol`, exit 1 and `turn.failed`.
  No PNG, report, findings, trace or replay was produced.
- [x] The logs, annotations and summary showed masked credentials and no
  reproduction text. The results ZIP contained only `anna.key.bin` and
  `anna.tgz.enc`. The app and build-log ZIPs also contained only encrypted
  payloads and a wrapped log key. The private diagnostics decrypted with the fork's key.
  A completed run is still needed to check for disclosure of final report
  text or typed values.

## GitHub Actions on 17 December 2026

GitHub accepted an Android-only retry of
[Anna's job](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919)
at 08:22 UTC. At 08:32 UTC it still showed only the original attempt in
the job history. The quota error belongs to the 16 December attempt.

## Offline checks on 17 December 2026

**446 passed, 5 skipped, 0 failures** on Apple Silicon with Python 3.13.18,
Bash 3.2, PowerShell 7.7.1 and Node 24.7.0. Two template-key checks passed
in the setup suite before configuration and skipped once the fork had its
own key. The three opt-in Playwright checks were outside the mobile run.

With those tools, Git, OpenSSL and `codex-cli 0.177.1` on PATH, activate
a Python virtual environment and run these commands from the repository root.

```bash
python3 -m pip install Pillow
npm install --prefix tests --no-save --no-package-lock --ignore-scripts @actions/expressions@0.3.62 yaml@2.9.1
CODEX_CLI_TEST=1 python3 -m unittest discover -s tests -v
```

The tests need loopback sockets. Check the skip reasons, especially for missing
`pwsh` or workflow dependencies. To repeat only the two installed CLI checks,
add `-p 'test_codex_*.py' -k test_installed_codex` after `discover -s tests`.
The separate [live CLI proof](codex-proof.md) used a synthetic screen and
ChatGPT sign-in. It provides no hosted device evidence.

| Check | Evidence |
| --- | --- |
| [Bash and PowerShell setup](../tests/test_setup.py) | All 23 checks passed with simulated GitHub access and disposable keys. Both onboarding flows exercised OpenAI-only setup, existing forks and secret failures. |
| [Dispatch](../tests/test_workflow.mjs) | The planner and GitHub expression evaluator selected the pinned CLI for mobile, rejected incompatible inputs before builds and retained Claude defaults, compatible providers and model-free Android modes. |
| [Android](../tests/test_codex_android.py) and [iOS](../tests/test_codex_ios.py) | All 62 tests passed across both platforms, including encrypted boot diagnostics, exploration, improvement, reproduction, custom briefs, isolation, action and time limits, missing evidence, and authentication, quota, rate-limit and runtime errors. |
| [Installed CLI](../tests/codex_mobile.py) | Anna and Sven each completed one scripted action with `gpt-6.2-sol` selected. The provider, devices and GitHub were stand-ins. The real CLI delivered two distinct PNGs per persona. OpenSSL and the collector recovered both PNGs, a linked report, matching findings and the finished status. |
| [Android replay](../tests/test_codex_android.py) | The simulated replay ran five steps without an extra model request. The trace recorded the selected model and referenced a private parameter. A separate replay-only dispatch passed with both agent CLIs disabled. |

## Repeat the hosted check

Use a trusted checkout of a [configured test repository](configuration.md#codex-in-github-actions).
Check that `gh repo view --json nameWithOwner` names the intended fork.
Use the branch containing the fork's own `results_public.pem` and keep its
private half on the collection machine. The two model sessions use API credit.
The reproduction steps below are public test data. They leave the expected
color out of the prompt so the first PNG supplies the input.

```bash
gh workflow run agent-testers.yml -R OWNER/REPO --ref BRANCH \
  -f app_dir=demo-app -f android_personas=anna -f ios_personas=sven -f web_personas=none \
  -f model=codex:gpt-6.2-sol -f replay_path=true \
  -f 'bug_report=Tiny Todo sign-up on a small screen. Before focusing a field, read the fill color of the Continue button from the first screenshot. Tap Name and enter that color as one lowercase English word as the dummy name. With the keyboard open, check the bottom of the form. Expected: Continue stays visible and usable. Reported: the keyboard covers Continue. Do not submit the form.'
```

Use the returned run ID and check its commit. Collect even if a job fails.
The collector keeps the encrypted files in `runs/RUN_ID/enc/` so you can
check the uploaded filenames alongside the decrypted results.

```bash
gh run watch RUN_ID -R OWNER/REPO
umask 077
SUMMARY_GROUPING=0 SUMMARY_WEBHOOK_URL='' bash scripts/collect.sh RUN_ID
```

Keep `runs/RUN_ID/` private. Record only run links, versions, statuses, counts
and limitations here. A successful workflow alone cannot close these checks.

- [ ] Verify both tester jobs installed Codex 0.177.1 and used the selected
  model. Record actual devices and any fallback. Compare settings with
  [Anna and Sven](../personas.json), including locale, theme and text size.
- [ ] For each persona, compare `01.png` with the initial element list and
  the subsequent typing action in `agent-events.jsonl`. Check the new PNG
  after typing and any paste prompt. Verify the reported verdict against
  the cited screenshots.
- [ ] Compare each Actions status with the collector and `SUMMARY.md`.
  Under `PERSONA/results/`, check `agent-output.json` and open both
  `PERSONA/report.md` and `PERSONA/findings.json`. Keep incomplete runs open.
- [ ] Inspect public logs, annotations and summaries for report text, typed
  data and credentials. Inspect each results archive before decryption.
  Expect only `PERSONA.key.bin` and `PERSONA.tgz.enc` inside each one.
- [ ] Verify [Android replay](replay.md#replay-a-codex-exploration) against
  `replay.json` and the job summary. Check `trace.json` for the selected
  `provenance.model` and parameter references, compare with the private
  `trace.params.json` and check that replay used no further model session.
