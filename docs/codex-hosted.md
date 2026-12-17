# Hosted Codex release checks

[Issue #12](https://github.com/soracel/mobile-agent-testers/issues/12) covers the
[Tiny Todo](../demo-app) Expo demo in GitHub Actions.

**Android passed. Release verification remains open for iOS.** Anna completed
the [keyboard reproduction](https://github.com/soracel/mobile-agent-testers/actions/runs/50020403351)
and the [visual check](https://github.com/soracel/mobile-agent-testers/actions/runs/50021869839).
Both replays passed. GitHub could not allocate a macOS runner for iOS.
Sven still needs a hosted Simulator run and private evidence review.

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
| [iOS build](https://github.com/soracel/mobile-agent-testers/actions/runs/49775615228/job/153345492633) | GitHub cancelled the first attempt after 15 minutes waiting for a hosted macOS runner. On 17 December the run ended as cancelled without a second build job. No Simulator started. |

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
  Todo and passed its foreground check. This attempt captured no screenshots.
- [x] The [job summary](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919#summary-153363085010),
  local collector and private summary agreed on `anna: incomplete (quota exhausted) (0 actions)`.
  The decrypted status named `gpt-6.2-sol`, exit 1 and `turn.failed`.
  No PNG, report, findings, trace or replay was produced.
- [x] The logs, annotations and summary showed masked credentials and no
  reproduction text. The results ZIP contained only `anna.key.bin` and
  `anna.tgz.enc`. The app and build-log ZIPs also contained only encrypted
  payloads and a wrapped log key. The private diagnostics decrypted with the fork's key.
  These checks covered only the incomplete run.

## GitHub Actions on 17 December 2026

GitHub listed the retry of [run 49780243919](https://github.com/soracel/mobile-agent-testers/actions/runs/49780243919)
as queued but created no new job and rejected cancellation. The old encrypted
APK was backed up, verified against its SHA-256 digest and removed from GitHub
to block the retry before the model step. The original results and build log
were retained. The following Android-only dispatches used fresh APKs at
[fe67a89](https://github.com/soracel/mobile-agent-testers/commit/fe67a89df13376bb7f559a447d7c1497964344d6).

### Android keyboard reproduction

[Run 50020403351](https://github.com/soracel/mobile-agent-testers/actions/runs/50020403351)
used Anna and the small-screen reproduction below. The
[tester job](https://github.com/soracel/mobile-agent-testers/actions/runs/50020403351/job/154193668964)
installed Codex CLI 0.177.1 and used `gpt-6.2-sol`. The Nexus 5 profile ran
Android 11 (API 30) without fallback. The runner checked en-GB and applied
the light theme and 1.3 font scale. The captures show a light interface and
large text. They cannot independently establish the numeric font scale.

- The [Actions summary](https://github.com/soracel/mobile-agent-testers/actions/runs/50020403351#summary-154193668964),
  collector and private summary agreed on two actions, 8,436 input tokens
  and 354 output tokens. Decryption recovered a complete status, exit 0,
  `turn.completed`, three PNGs, a linked report and matching findings.
- The first and third captures confirmed the reported keyboard obstruction.
  The input differed from the requested button color, so this run alone
  cannot show that the initial screenshot guided the choice of input.
- The trace named the selected model and used a secret parameter for text
  entry. The parameter matched the private typing event. A case-insensitive
  match in pre-existing metadata limited this privacy check.
  The four-step replay passed in 18 seconds. The event stream showed one
  Codex session. Replay used the [model-free runner](../scripts/ecr_replay.py).
- All three artifact digests matched. The results ZIP contained only
  `anna.key.bin` and `anna.tgz.enc`. The build log and APK were also encrypted.
  Public logs, annotations and summaries showed no report text, unmasked
  credentials or exact typed value. The four warnings concerned GitHub
  Actions deprecations.

### Android visual check

[Anna's second job](https://github.com/soracel/mobile-agent-testers/actions/runs/50021869839/job/154198538209)
used the same Nexus 5 profile, settings, CLI version and model. This time the
test required a specific input derived from the button fill. The answer was
absent from the reproduction steps, initial element list and initial XML.

- The [Actions summary](https://github.com/soracel/mobile-agent-testers/actions/runs/50021869839#summary-154198538209),
  collector and private summary agreed on four actions, 17,494 input tokens
  and 583 output tokens. The status showed exit 0 and `turn.completed`.
  All five PNGs matched the images in the device events byte for byte.
- The typing event matched the button color in the initial PNG. The field
  showed the same word after entry, keyboard dismissal and a focus change.
  The linked report and findings correctly marked the synthetic text mismatch
  as unreproduced. A negative verdict here is a completed test.
- The trace named `gpt-6.2-sol` and referenced a secret parameter. Its private
  value matched the typing event and was absent from the trace even ignoring
  case. The event stream contained one Codex session. The six-step replay
  passed in 20 seconds without a model.
- All three ZIP digests and encrypted contents passed the same checks as the
  first run. Public logs, annotations and summaries showed no report text,
  typed value or unmasked credentials. The same four deprecation warnings
  appeared.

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
private half on the collection machine. Each persona uses API credit.
For Android alone set `ios_personas=none`. For iOS alone set
`android_personas=none` and remove `replay_path`.

The following visual check uses a synthetic report. It makes the color of
the button essential to the test without supplying the answer. A verdict
of `no` is valid when the field displays the chosen word correctly.

```bash
gh workflow run agent-testers.yml -R OWNER/REPO --ref BRANCH \
  -f app_dir=demo-app -f android_personas=anna -f ios_personas=sven -f web_personas=none \
  -f model=codex:gpt-6.2-sol -f replay_path=true \
  -f "bug_report=Tiny Todo sign-up: wrong text after entering a color word in Name. Steps to reproduce: 1. On the initial screen, identify the solid background color of the Continue button behind its white lettering from the screenshot. 2. Tap the empty Name field. 3. Type exactly the one lowercase basic English color word for that button background into Name. This color word is the required test input. A person's name or any substitute invalidates the test. 4. Compare the visible Name value to the color of the button on the initial screen. Stop without submitting. Expected: the field displays the same color word that was entered. Reported: the field displays a different word."
```

For the keyboard reproduction in [run 50020403351](https://github.com/soracel/mobile-agent-testers/actions/runs/50020403351),
replace the final argument with this public test input.

```bash
  -f 'bug_report=Tiny Todo sign-up on a small screen. Before focusing a field, read the fill color of the Continue button from the first screenshot. Tap Name and enter that color as one lowercase English word as the dummy name. With the keyboard open, check the bottom of the form. Expected: Continue stays visible and usable. Reported: the keyboard covers Continue. Do not submit the form.'
```

Use the returned run ID and check its commit. Inspect the ZIPs before
decryption. Each persona ZIP should contain only `PERSONA.key.bin` and
`PERSONA.tgz.enc`. Collect even if a job fails. The collector keeps the
encrypted files in `runs/RUN_ID/enc/`.

```bash
gh run watch RUN_ID -R OWNER/REPO
umask 077
SUMMARY_GROUPING=0 SUMMARY_WEBHOOK_URL='' bash scripts/collect.sh RUN_ID
```

Keep `runs/RUN_ID/` private. Record only run links, versions, safe outcomes
and limitations here. Use these checks to review each new run.

- [x] Android completed the device, visual evidence, collection, privacy and
  replay checks above.
- [ ] iOS still needs the device, visual evidence, collection and privacy
  checks below on a hosted Simulator.

1. Verify the tester job installed Codex CLI 0.177.1 and used the selected
   model. Record the actual device and any fallback. Compare settings with
   [Anna or Sven](../personas.json), including locale, theme and text size.
2. Compare `01.png` with the initial element list and subsequent typing action
   in `agent-events.jsonl`. Check the new PNG after typing and any paste prompt.
   Verify the reported verdict against the cited screenshots.
3. Compare the Actions status with the collector and `SUMMARY.md`.
   Under `PERSONA/results/`, check `agent-output.json` and open both
   `PERSONA/report.md` and `PERSONA/findings.json`. Keep incomplete runs open.
4. Inspect public logs, annotations and summaries for report text, typed
   data and credentials.
5. Verify [Android replay](replay.md#replay-a-codex-exploration) against
   `replay.json` and the job summary. Check `trace.json` for the selected
   `provenance.model` and parameter references, compare with the private
   `trace.params.json` and check that replay used no further model session.
