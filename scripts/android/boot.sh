#!/usr/bin/env bash
# One disposable hosted runner per persona. Boot in a separate Actions step
# so the SDK, emulator and adb server start before any model credentials exist.
set -eu
tools="$ANDROID_HOME/cmdline-tools/latest/bin"
image="system-images;android-$API_LEVEL;google_apis;x86_64"
yes | "$tools/sdkmanager" --licenses >/dev/null
"$tools/sdkmanager" --install platform-tools emulator "$image" >/dev/null
export PATH="$ANDROID_HOME/platform-tools:$PATH"
echo "$ANDROID_HOME/platform-tools" >> "$GITHUB_PATH"

boot_failed() {
  mkdir -p results
  cp "$RUNNER_TEMP/$1" results/
  echo "::error::$2 Check $1 in the encrypted results."
  exit 1
}

# Keep the SDK and emulator on the same AVD directory even when their defaults differ.
export ANDROID_AVD_HOME="$RUNNER_TEMP/avd"
mkdir -p "$ANDROID_AVD_HOME"
if ! echo no | "$tools/avdmanager" create avd --name tester --package "$image" --device "$PROFILE" \
    > "$RUNNER_TEMP/avdmanager.log" 2>&1 || [ ! -s "$ANDROID_AVD_HOME/tester.ini" ]; then
  boot_failed avdmanager.log "Android device creation failed."
fi

"$ANDROID_HOME/emulator/emulator" -avd tester -port "${ANDROID_SERIAL#emulator-}" \
  -memory 4096 -cores 2 -no-window -gpu swiftshader -no-snapshot \
  -noaudio -no-boot-anim -dns-server 127.0.0.1 > "$RUNNER_TEMP/emulator.log" 2>&1 < /dev/null &
pid=$!
until [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ]; do
  if ! kill -0 "$pid" 2>/dev/null; then
    boot_failed emulator.log "Android emulator exited during boot."
  fi
  sleep 2
done
adb shell input keyevent 82
for setting in window_animation_scale transition_animation_scale animator_duration_scale; do
  adb shell settings put global "$setting" 0.0
done
