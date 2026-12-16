# Test your own app

English · [简体中文](../i18n/zh-CN/docs/configuration.md) · [日本語](../i18n/ja/docs/configuration.md) · [Español](../i18n/es/docs/configuration.md) · [Português](../i18n/pt-BR/docs/configuration.md) · [Tiếng Việt](../i18n/vi/docs/configuration.md) · [Türkçe](../i18n/tr/docs/configuration.md) · [Deutsch](../i18n/de/docs/configuration.md) · [हिन्दी](../i18n/hi/docs/configuration.md) · [한국어](../i18n/ko/docs/configuration.md) · [العربية](../i18n/ar/docs/configuration.md) · [Русский](../i18n/ru/docs/configuration.md) · [Bahasa Indonesia](../i18n/id/docs/configuration.md) · [Italiano](../i18n/it/docs/configuration.md)

## Codex in GitHub Actions

Use Codex for [exploration, walkthroughs, bug reproduction and custom missions](#codex-briefs)
on Android and iOS, together or separately. The workflow checks the selection
before either build and never switches agent CLIs on failure.

**New repository.** In your testers checkout, sign in with `gh auth login`.
Run `./setup.sh` in Bash or `.\setup.ps1` in PowerShell. Check the repository
name, choose **3** and paste an [OpenAI API key](https://platform.openai.com/api-keys)
at the hidden prompt. Setup saves it as the Actions secret `OPENAI_API_KEY`
and skips the credential prompt if a supported secret already exists. It
also sets up `ARTIFACT_PASSPHRASE` and commits the public results key.

**Configured fork.** Keep your results key, passphrase and any Claude secrets.
Skip setup and run this command in either shell, replacing `OWNER/REPO` with
your testers fork. Paste the API key only when GitHub CLI prompts you.

```bash
gh secret set OPENAI_API_KEY -R OWNER/REPO
```

**Model selection.** Use `codex:<model-id>` in the Actions **model** field
or with `gh`. Choose an image-capable ID from the pinned Codex CLI 0.177.1
catalog (`codex debug models --bundled`) that your OpenAI API project can
use. Planning removes the first `codex:` and passes the same ID, including
case, to every selected mobile tester. For example, if you have access to
`gpt-5.5`, run

```bash
gh workflow run agent-testers.yml -R OWNER/REPO -f model=codex:gpt-5.5 \
  -f android_personas=anna -f ios_personas=sven
```

Set either persona list to `none` to skip that platform. If planning fails,
correct the named setting and dispatch again.

| Selection | Correction in the planning error |
|---|---|
| Bare `codex`, `codex:` or a whitespace-only ID | Set `model` to `codex:<model-id>` with a nonblank model ID. |
| Anthropic-compatible endpoint | Clear `llm_base_url`. To keep the endpoint, use its unprefixed model name with Claude Code. |
| Any web persona, even alongside mobile personas | Set `web_personas` to `none`. |
| `map=robot+agent` or `map=robot+haiku` | Set `map` to `none`, `robot` or `changes`. |
| `briefs/map.md` or `briefs/repair.md` | Change `brief` to `AGENT_BRIEF.md`. |
| `replay_traces` with model-assisted repair, including `repair=3, public` | Clear `repair` to replay without a model. |

**Android without a model.** Use `map=robot`, `map=changes` or
`replay_traces` with repair disabled. Android skips agent installation and
model credentials. Set `ios_personas=none` and `web_personas=none` for a
fully model-free run. Selected iOS and web personas still need an agent.
`replay_path` replays a new trace after an agent runs.

Your OpenAI API account pays for usage separately from ChatGPT. Keep personal
ChatGPT login files off GitHub. The selected model receives screenshots,
visible text, persona and device details, the brief and any bug report.
Use test data and review [privacy and result storage](../PRIVACY.md).

### Codex briefs

Add one of these options to the dispatch command above. Each persona uses
the same restricted device tools and receives a numbered screenshot and
visible elements at launch and after every device action.

| Mission | Dispatch option | What to look for in the private summary |
|---|---|---|
| [Explore](../AGENT_BRIEF.md) | Leave both inputs at their defaults | Score out of 10 and issues by severity. An empty issue list is valid. |
| [Walk through the persona's goal](../briefs/improve.md) | `-f brief=briefs/improve.md` | **Walkthrough** shows `yes`, `partly` or `no`, the verified action count and score. **Improvements** lists up to seven suggestions per persona with impact, area, screen, reason and screenshot numbers. |
| [Reproduce one bug](../briefs/reproduce.md) | `-f 'bug_report=owner/repo#123'` | **Reproduction** shows each verdict, evidence and a note. Other issues go in the ordinary issue table. |
| [Focus on a feature](../briefs/ankidroid.md) | `-f brief=briefs/ankidroid.md` | The custom goal uses exploration's score and issues. |

For reproduction, supply an issue reference, GitHub issue URL or plain steps in
`bug_report`. Keep the default brief or select `briefs/reproduce.md`. The tester
treats the report as untrusted data and tries only the steps inside the app.
`yes` means the same symptom appeared, `no` means every step worked as expected,
and `unclear` means a step was blocked or the symptom differed. Open the cited
screenshots to check what happened at the decisive step.

To run a custom mission, commit a UTF-8 Markdown file under `briefs/` in your
testers fork. For example, save this as `briefs/search.md` and pass
`-f brief=briefs/search.md`.

> Follow AGENT_BRIEF.md. Focus on searching for an item, clearing the search
> and trying a query with no matches. Describe how you recovered.

Reference `AGENT_BRIEF.md` or explicitly keep both `report.md` and
`findings.json`. Leave `bug_report` empty. Planning rejects symlinks,
paths outside the brief directory, mapping, repair and known alternate output
formats. A custom mission cannot grant new tools, change the schema or choose
where files are written.

The runner writes both files under `results/PERSONA/`. Every report needs
a nonempty narrative and at least one captured screenshot. Each issue,
improvement and reproduction verdict needs its own reference to observed
screens. A documented blocked goal, a negative verdict or a blocked step
can **complete** a persona run. Missing fields, an incorrect action count
or an unknown screenshot make the run **incomplete**, even after a successful
agent exit. Check the [recovery steps](#collect-and-recover) before retrying.

### Limits per Codex persona

Set Actions **repository variables** in Settings → Secrets and variables →
Actions → Variables. The [local check](local.md) reads environment variables
with the same names. Omit them for the defaults.

| Variable | Default | What counts |
|---|---|---|
| `CODEX_MAX_ACTIONS` | 40 | Device interactions such as taps and swipes. Screenshots are free of this limit. The tester can still report at the cap. |
| `CODEX_TIMEOUT_MINUTES` | 20 | Mission time, including reporting. Building the app, booting the device and setup are excluded. |

Use positive whole numbers without leading zeros. Invalid values stop planning
before a build. Allow time for setup, encryption and upload within the
[six-hour hosted job limit](https://docs.github.com/en/actions/reference/limits).
The hosted maximum is 330 minutes, leaving 15 minutes each for setup and
upload. After boot, the tester checks that the full mission still fits with
15 minutes left for collection. If setup ran long, retry or lower the timeout.
Optional Android `replay_path` stops at the start of that collection window.
These limits do not cap spending. Check the token counts in the job summary
and the charges in your OpenAI API account.

### Collect and recover

Run `bash scripts/collect.sh RUN_ID` from your testers checkout within 14 days.
Open `runs/RUN_ID/SUMMARY.md` and check **Codex persona runs**. A documented
blocked goal can be a complete test. Missing or invalid evidence produces a
warning and an **incomplete** result even when Actions passes. Incomplete
results are excluded from scores and clean counts.

- For a missing key, set `OPENAI_API_KEY` on the testers repo. If startup
  fails, check the bundled ID, pinned CLI and restricted device tools. Restore
  the verified configuration before retrying. Never broaden permissions.
- For incomplete runs, check `runs/RUN_ID/PERSONA/results/agent-output.json`
  and the private `agent-events.jsonl`, `agent-errors.txt` and `device.log`.
  Reports, findings and numbered screenshots live under `results/PERSONA/`.
  Replace rejected keys, check quota, retry rate limits with fewer personas,
  or adjust the timeout after inspecting the last capture. Rerun just the
  affected personas and set unused platforms to `none`.

## Workflow inputs

Omitting `model` selects Claude Code with `sonnet`, even when an OpenAI key
is configured. Unprefixed models also use Claude Code. This example uses
the Claude default.

```bash
gh workflow run agent-testers.yml -f source_repo=you/app -f app_id=com.you.app \
  -f android_personas=anna,malik -f ios_personas=clara,jonas
```

| Input | |
|---|---|
| `source_repo`, `ref` | App repo and branch (empty = this repo). Private repo: add a read-only `SOURCE_REPO_TOKEN` secret |
| `app_dir`, `app_id` | App folder, Android package / iOS bundle id (if the other platform uses another id, it is read from its built app) |
| `android_personas`, `ios_personas` | Ids from [personas.json](../personas.json), one phone each, `all`, or `none` to skip a platform. 20 ready: 14 languages, right to left, tablets, text from small to the largest accessibility size, increased contrast, reduced motion, a color blindness filter and a flaky network |
| `brief` | Agent instructions: [AGENT_BRIEF.md](../AGENT_BRIEF.md) to explore, [briefs/improve.md](../briefs/improve.md) for an improvement report, [briefs/map.md](../briefs/map.md) to find every screen for the [dashboard](dashboard.md) map, or your own for one feature |
| `bug_report` | A bug to reproduce instead of exploring: an issue (`owner/repo#123` or its URL) or the steps as text. Each agent follows it on its own device ([briefs/reproduce.md](../briefs/reproduce.md)) |
| `web_personas`, `web_url` | Ids of web personas (`tom`, `amelie`, `lena`, `arjun`), `all`, or `none` (default), and the address of the site to test. The other platforms keep their defaults, so set `android_personas=none` and `ios_personas=none` for a web-only run. |
| `model`, `llm_base_url` | Claude Code defaults to `sonnet`. Use `haiku` to spend less, or set `llm_base_url` and `LLM_API_KEY` for an [Anthropic-compatible API](cheaper-models.md). For [Codex](#codex-in-github-actions), use `codex:<model-id>` and leave `llm_base_url` empty. |
| `framework` | `auto` (default) or force one of the frameworks below |
| `android_build` + `apk_path`, `ios_build` + `ios_app_path` | Your own build command, or a download of a prebuilt app (paths relative to `app_dir`) |
| `build_args` | Extra arguments for the automatic build of both platforms, like `--dart-define=API_URL=https://staging.example.com` for Flutter (Gradle and xcodebuild arguments for the others). Keys go in a `BUILD_ARGS` secret: run inputs are public on a public repo. The app's own build code can read that secret too, so use a short-lived or staging key, never a long-lived one |
| `block_hosts` | Analytics hosts blocked during tests |
| `record_video` | Screen recording of each phone, encrypted with the reports |
| `replay_path` | Experimental, Android: after each agent, its path is replayed on the same phone with no model ([docs/replay.md](replay.md)) |
| `replay_traces`, `replay_times` | Experimental, Android: no agent. The traces kept in a folder of the repo are replayed `replay_times` times each (20 by default) on each persona's phone, with no model ([docs/replay.md](../docs/replay.md#replay-kept-traces-many-times)) |
| `map` | Experimental, Android: map every screen first. `robot`: a robot with no model, free. `robot+agent`: the robot, then an agent only for the forms it could not pass. `robot+haiku`: the same, Haiku first and your model only if Haiku opens nothing new. `changes`: no model, what changed since the kept map, and the kept traces replayed once. Use one persona ([docs/dashboard.md](dashboard.md)) |

**Supported out of the box** (detected automatically):

| Framework | Android | iOS Simulator |
|---|---|---|
| Flutter | `flutter build apk --debug` | `flutter build ios --simulator` |
| React Native / Expo | Gradle release | Xcode, arm64 |
| Native Kotlin / Java, Swift / Objective-C | Gradle debug | Xcode, arm64 |
| Kotlin Multiplatform | Gradle debug | Xcode project of the iOS app |
| Capacitor / Ionic | Gradle debug after `cap sync` | Xcode after `cap sync` |
| NativeScript (beta) | `ns build android` (debug) | `ns build ios` (simulator) |
| .NET MAUI (beta) | `dotnet publish` | `dotnet build` for `iossimulator-arm64` |
| Anything else | `android_build` + `apk_path` | `ios_build` + `ios_app_path` |

Agents read the screen from screenshots and the accessibility tree, so any UI
toolkit works. Labelled widgets (Flutter `Semantics`, `contentDescription`,
`accessibilityLabel`) give them more precise tap targets.
