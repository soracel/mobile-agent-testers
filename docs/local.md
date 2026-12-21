# Local runs on an Apple Silicon Mac

From the testers checkout, replace `<model-id>` with an image-capable model ID
listed by both `codex debug models` (your ChatGPT sign-in) and
`codex debug models --bundled` (the definitions shipped with Codex CLI).
For example, use `--model codex:gpt-6.2-sol` if both catalogs include it.
The launcher never substitutes another model. The `run` command uses the
saved ChatGPT sign-in with `codex-cli 0.177.1`. Usage counts against that
account. There is no fallback to API billing.

## Run several personas together

To test two Android personas and one iOS persona with prebuilt apps, run

```bash
python3 scripts/local.py run --model 'codex:<model-id>' \
  --android grace,malik --apk-path "/path/to/shop.apk" \
  --ios clara --ios-app-path "/path/to/Shop.app"
```

Select each ID once. The launcher checks the whole selection before
building, copies each prebuilt app once and verifies both apps before
creating a device. It runs Android personas first, then iOS personas, in
the order listed for each platform. Each gets a fresh device and its own
action and time limits. You can omit either platform and its app options.

Keep your MacBook lid open. You can lock the screen or let the display turn
off. During builds and persona runs, the launcher uses `caffeinate -i` to
prevent idle system sleep. Closing the lid or putting the Mac to sleep
manually can still interrupt a run. The launcher releases the sleep
assertion when it exits.

## Build from one local snapshot

Pair a trusted Bash command with its exact output path for each platform
you want to build. For example, if your project has two build scripts, use

```bash
python3 scripts/local.py run --model 'codex:<model-id>' \
  --app-dir "/path/to/Shop" \
  --android grace,malik --android-build './build-android.sh' --apk-path out/shop.apk \
  --ios clara --ios-build './build-simulator.sh' --ios-app-path out/Shop.app
```

Each command runs once from its own temporary copy of the same project.
Save edits before starting. The snapshot includes uncommitted and untracked
files and skips Git metadata and the testers' `runs/` directory. Keep links
relative and inside the project. Use project-relative output paths. The
launcher clears the declared output in that platform's copy before the build,
so a stale app cannot pass for a new one. Produce an installable arm64-compatible
APK or an arm64 Simulator app for the selected runtimes.

To mix a custom Android build with a prebuilt iOS app, omit `--ios-build`
and set `--ios-app-path` to the existing bundle. Prebuilt paths are absolute
or relative to your current directory. The `run` command needs an explicit
app path per platform. The framework checks below are available with `check`.

**Use only trusted projects and commands.** The launcher runs builds as
your Mac user. Keep writes relative to the temporary project. Build scripts
can still use absolute paths, change shared caches and contact services.
Keep secrets out of the command line and build output.

## Test a prebuilt Android APK

Use a trusted, installable APK with one Android persona. For example, run
Grace with large text and high contrast.

```bash
python3 scripts/local.py run --model 'codex:<model-id>' \
  --android grace --apk-path "/path/to/app.apk"
```

The launcher checks the package and minimum SDK against the oldest selected
Android API level. It creates a fresh arm64 emulator with the exact profile
and API level, applies the persona settings, installs the APK and checks
the foreground package before starting the restricted tester.
After success, failure or Ctrl-C, the launcher removes its temporary files and
emulator. You can leave other emulators and phones connected.

**Analytics blocking is off by default.** To request exact names, add
`--block-hosts "analytics.example.com metrics.example.org"`. The launcher
overrides those names in the emulator's hosts file and checks for IPv4 and
IPv6 loopback addresses before launching the app. If any check fails, the
run stops. This leaves the Mac's DNS and firewall unchanged. Subdomains
need their own entries. Direct IP connections and apps with their own
resolvers can bypass hosts files. Use a Google APIs or default image with
`adb root` for blocking or language changes.

## Test a prebuilt iOS Simulator app

Use an arm64 Simulator `.app` directory. For example, run Sven in Swedish
with the largest accessibility text size, increased contrast and reduced motion.

```bash
python3 scripts/local.py run --model 'codex:<model-id>' \
  --ios sven --ios-app-path "/path/to/Debug-iphonesimulator/Shop.app"
```

The launcher checks the bundle, its arm64 executable and their minimum
iOS versions against the selected runtime. It copies the app into a
temporary directory and creates a fresh arm64 Simulator with the exact model
and iOS major version. The launcher allows up to five minutes for the
Simulator to start and report that it is ready. It sets the language,
keyboard, location and display preferences on that Simulator. After launch,
the launcher waits up to 90 seconds for AXe to identify the app's process
in the foreground. The tester's time budget starts only after this check passes.
The launcher removes its Simulator and temporary copy after success, failure
or Ctrl-C. You can leave other Simulators running.

If `simctl boot` fails, check the first error in `device.log`. A later
message saying the device is already shut down can come from cleanup.
Try starting the same model and runtime in Xcode. Once it starts, retry
just the iOS personas with `--ios` and `--ios-app-path`.

**Analytics blocking is off by default.** The Simulator shares the Mac's
resolver. Use `--block-hosts "analytics.example.com metrics.example.org"`
to require existing blocks. For each exact name the launcher checks that
both IPv4 and IPv6 resolve only to loopback or unspecified addresses
(`127.0.0.1`, `::1`, `0.0.0.0` or `::`). Missing, ambiguous or external
answers stop the run before launch. The launcher leaves the Mac's DNS,
firewall and Simulator preferences unchanged. Direct IP connections and
custom resolvers can bypass these checks.

## Review local results

Open `SUMMARY.md` in the printed `runs/local-…/` directory. A warning means
the persona run is incomplete even if the command exits successfully.
The remaining personas can still run. The summary excludes incomplete runs
from scores and clean counts. A setup error or Ctrl-C stops the sequence
and keeps a summary of the personas attempted so far.

If a build fails, check `build-android.log` or `build-ios.log` in that
directory. The launcher stops before creating any device. Check `local.log`
for unexpected launcher errors.
If you see `model unavailable`, check both catalogs and select a model your
account can use. A rejection before the first screen leaves no screenshots.
Look in `<persona>/results/` for `agent-output.json`, events, errors and
`device.log`. Its `<persona>/` subdirectory contains the screenshots and
reports. Android also saves `actions.tsv` and screen trees.

If the runner blocks an out-of-bounds gesture or a second initial screen
request, the device never receives it. If you see `device observation lost`,
the last gesture may already have run. The tester stops before another
action and keeps the available evidence. Check the last screenshot and
`runner.log` before rerunning just the affected persona.

Complete Android runs with replayable actions produce `trace.json` and
`trace.params.json`. Keep the whole directory private,
including typed values and partial evidence after interruption.

## Check prerequisites for either platform

```bash
python3 scripts/local.py check --model 'codex:<model-id>' \
  --android malik,grace --ios yuki,amira
```

This command **only checks prerequisites**. It lists problems across both
platforms and exits nonzero if any check fails. It never builds, boots devices,
installs tools or starts a model session. Both `check` and `run` ask Codex CLI
for the two model catalogs before starting a device. The CLI may refresh
its list over the network. Catalogs can be stale, so passing this check
cannot guarantee model access, remaining quota or a successful app launch.

## What to have installed

- Use a native arm64 terminal, Python 3.9 or later with Pillow, and Codex CLI
  with an existing [ChatGPT sign-in](https://developers.openai.com/codex/auth/).
  The check reads the status via `codex login status` and requires ChatGPT.
  Use `codex login` to sign in if needed. Unset `OPENAI_API_KEY`, `CODEX_API_KEY`,
  `CODEX_ACCESS_TOKEN`, `OPENAI_BASE_URL` and `LLM_BASE_URL` in this shell.
  Local checks require no GitHub setup or API billing.
- **Android** needs Java and the Android SDK with command-line tools
  (`avdmanager`), platform tools (`adb`), build tools (`aapt2`) and the emulator.
  Set `ANDROID_HOME` if the SDK is outside `~/Library/Android/sdk`.
  Check the exact profile ID with `avdmanager list device -c`. Use SDK Manager
  to install an arm64-v8a image for the persona's exact API level (Google
  APIs, default Android or Google Play). For automatic builds also install
  the project's SDK Platform. Its version can differ from the emulator's.
- **iOS** needs Xcode with `xcrun simctl`, AXe (`axe`) and a Simulator runtime
  supporting the exact model. Any installed patch within the requested iOS
  major version qualifies. Check runtimes in Xcode Settings.

## Choose what to check

Use comma-separated IDs from [personas.json](../personas.json), `all` for
every persona on one platform or `none` to skip it. Omitted platforms are
skipped. A missing match stops the entire selection.

| Input | What the check expects |
| --- | --- |
| No project options | The bundled Expo demo. Have Node, npm and npx available, plus a JDK for Android and Xcode with CocoaPods for iOS. |
| `--app-dir DIR` | A trusted local project. The [framework detector](../scripts/build/detect.sh) selects the tools and project files to check for each platform. |
| `--apk-path FILE` or `--ios-app-path DIR` | A prebuilt APK or Simulator `.app` relative to the current directory or at an absolute path. Checks package structure, looks for arm64 support in APKs with native libraries and uses Xcode's `vtool` to verify the arm64 Simulator executable. Skips source build tools for that platform. |
| `--android-build COMMAND` or `--ios-build COMMAND` | A trusted Bash command paired with the corresponding output option above. Give a project-relative output path. Only `run` executes the command. Install its dependencies yourself. |
| `--brief FILE` | Defaults to [exploration](../AGENT_BRIEF.md). Use [improvement](../briefs/improve.md), [reproduction](../briefs/reproduce.md) or a UTF-8 custom brief referencing `AGENT_BRIEF.md` or both `report.md` and `findings.json`. Mapping and repair are unsupported. |
| `--bug-report FILE` | A nonempty local UTF-8 file of reproduction steps. Required for reproduction. Supplying it with the default brief selects reproduction. |

Set `CODEX_MAX_ACTIONS` and `CODEX_TIMEOUT_MINUTES` to positive whole numbers
to override the default **40 device actions and 20 minutes per persona**.
Build and boot time are excluded.

## Privacy

The check sends no test content. During a persona run the model receives
screenshots, visible text, the persona, device details, brief and any bug
report. Use test data. Local results stay in plaintext under the Git-ignored
`runs/` directory. Local runs upload no artifacts and skip summary webhooks
and Claude grouping. An app can still contact its own services.
