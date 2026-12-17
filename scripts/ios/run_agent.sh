#!/usr/bin/env bash
# Simulator booted: checks blocked hosts, applies the persona's settings,
# installs and launches the app, then hands the simulator to the selected agent.
set -uo pipefail
source scripts/codex_runner/setup.sh ios || exit 1
if [ "${AGENT:-}" = codex ] && [[ ! "${UDID:-}" =~ ^[[:xdigit:]]{8}(-[[:xdigit:]]{4}){3}-[[:xdigit:]]{12}$ ]]; then
  echo "::error::Set UDID to the assigned iOS Simulator UUID" >&3
  exit 1
fi
: "${UDID:?}"
mkdir -p "results/$PERSONA"
for h in $BLOCK_HOSTS; do
  if curl -s -m 6 -o /dev/null "https://$h/"; then echo "$h reachable: aborting"; exit 1; fi
done
xcrun simctl ui "$UDID" appearance "${THEME:-light}" || setup_failed
xcrun simctl ui "$UDID" content_size "${TEXT_SIZE:-large}" || setup_failed
# Accessibility settings, before the app starts so it reads them at launch
A11Y=""
if [ "${INCREASE_CONTRAST:-false}" = true ]; then
  if xcrun simctl ui "$UDID" increase_contrast enabled; then
    A11Y="$A11Y, increase contrast on"
  else
    setup_failed
    echo "increase_contrast not supported by this Xcode: persona runs without it"
  fi
elif [ "${AGENT:-}" = codex ]; then
  xcrun simctl ui "$UDID" increase_contrast disabled || exit 1
  A11Y="$A11Y, increase contrast off"
fi
if [ "${REDUCE_MOTION:-false}" = true ]; then
  # simctl ui has no reduce motion setting: the simulator reads this key
  if xcrun simctl spawn "$UDID" defaults write com.apple.Accessibility ReduceMotionEnabled -bool true; then
    A11Y="$A11Y, reduce motion on"
  else
    setup_failed
    echo "Could not set reduce motion: persona runs without it"
  fi
elif [ "${AGENT:-}" = codex ]; then
  xcrun simctl spawn "$UDID" defaults write com.apple.Accessibility ReduceMotionEnabled -bool false || exit 1
  A11Y="$A11Y, reduce motion off"
fi
if [ -n "${COLOR_FILTER:-}" ]; then
  export COLOR_FILTER
  A11Y="$A11Y, color filter $COLOR_FILTER (your screenshots show the colors as a person with $COLOR_FILTER sees them: report what can only be told apart by color, not the changed colors themselves)"
fi
xcrun simctl location "$UDID" set "$GEO" 2>/dev/null || setup_failed
APP=$(find app -maxdepth 2 -name '*.app' -type d | head -1)
xcrun simctl install "$UDID" "$APP" || { echo "install failed"; exit 1; }
# The bundle id inside the app wins: it often differs from the Android package
# (a new Flutter app is com.example.myApp on iOS, com.example.my_app on Android)
BID=$(python3 -c 'import plistlib, sys
with open(sys.argv[1], "rb") as info:
    bundle = plistlib.load(info)["CFBundleIdentifier"]
if not isinstance(bundle, str) or not bundle or bundle.startswith("-"):
    sys.exit(1)
print(bundle)' "$APP/Info.plist" 2>/dev/null) || setup_failed
if [ -n "$BID" ] && [ "$BID" != "$APP_ID" ]; then echo "Bundle id read from the app (differs from app_id)"; APP_ID=$BID; fi
export APP_ID
case "$APP_ID" in ""|*[!A-Za-z0-9._-]*) echo "::error::invalid bundle id from the app or app_id: refusing to launch it"; exit 1 ;; esac
xcrun simctl launch "$UDID" "$APP_ID" || setup_failed
sleep 8
# Check screenshot and accessibility access before a paid session. Keep the
# probe isolated from the session's display memo and numbered evidence.
TRANSLATION_FAILED=75
check_screen() (
  probe=$(mktemp -d "${RUNNER_TEMP:-/tmp}/ios-screen.XXXXXXXX") || exit 1
  trap 'rm -rf "$probe"' EXIT
  env -i PATH="$PATH" HOME="$HOME" RUNNER_TEMP="$probe" UDID="$UDID" APP_ID="$APP_ID" \
    COLOR_FILTER="${COLOR_FILTER:-}" python3 scripts/ios/screen.py "$probe" 00 --json >/dev/null 2>"$probe/error" && exit 0
  cat "$probe/error" >&2
  # AXe can fail to translate the frontmost app even when simctl captures a PNG.
  if grep -q '^Error: No translation object returned for simulator' "$probe/error"; then
    if [ "${1:-}" = diagnose ] && [ -f "$probe/00-raw.png" ]; then
      cp "$probe/00-raw.png" results/setup-screen.png || exit 1
    fi
    exit "$TRANSLATION_FAILED"
  fi
  exit 1
)
screen_ready() {
  local first second
  check_screen && return 0
  first=$?
  sleep 5
  check_screen diagnose && return 0
  second=$?
  [ "$first" = "$TRANSLATION_FAILED" ] && [ "$second" = "$TRANSLATION_FAILED" ] || return 1
  # Recover this disposable Simulator only, and only once before the session.
  xcrun simctl spawn "$UDID" launchctl kickstart -k user/foreground/com.apple.CoreSimulator.bridge || return 1
  sleep 8
  check_screen || return 1
  rm -f results/setup-screen.png
}
if [ "${AGENT:-}" = codex ]; then
  screen_ready || exit 1
else
  python3 scripts/ios/screen.py "$RUNNER_TEMP/warmup" 00 >/dev/null 2>&1 || true
fi
# Optional screen recording, kept in results/ (encrypted like the rest)
REC=""
if [ "${RECORD_VIDEO:-false}" = true ]; then
  mkdir -p "results/$PERSONA/video"
  set -m   # own process group: a background job of a script would ignore the SIGINT that ends the file
  xcrun simctl io "$UDID" recordVideo --codec=h264 --force "results/$PERSONA/video/rec_01.mp4" > "$RUNNER_TEMP/rec.log" 2>&1 &
  REC=$!; set +m; sleep 2
fi
# The agent (another model API if llm_base_url is set)
source scripts/mobile_agent.sh || exit 1
DEVICE_TOOLS="Bash(bash scripts/ios/gesture.sh:*),Bash(python3 scripts/ios/screen.py:*),Bash(python3 scripts/ios/type.py:*)"
SETTINGS="Device: $DEVICE, text size ${TEXT_SIZE:-large}, theme ${THEME:-light}${A11Y}, language $LOCALE."
if [ "${AGENT:-}" = codex ]; then trap - EXIT; fi
run_mobile_agent \
  "Read $BRIEF and personas.json, then do the mission until the final report. PERSONA=$PERSONA PLATFORM=ios APP_ID=$APP_ID. $SETTINGS The simulator is already booted and the tools find it on their own (UDID is set): use the commands of the brief directly. Report anything that does not fit this screen (cut text, off-screen buttons, under the notch or home bar, broken layout)." \
  "$DEVICE_TOOLS"
CODE=$?
if [ -n "$REC" ]; then
  kill -INT "$REC" 2>/dev/null
  for _ in $(seq 1 30); do kill -0 "$REC" 2>/dev/null || break; sleep 1; done
  cat "$RUNNER_TEMP/rec.log"; ls -l "results/$PERSONA/video"
fi
echo "Agent finished (exit $CODE), $(ls "results/$PERSONA" | wc -l) files"
if [ "${AGENT:-}" = codex ] && [ "$CODE" != 0 ]; then exit 1; fi
