"""Read installed device inventories without creating an emulator or simulator."""
import json
import os
from pathlib import Path
import shutil

from local_tools import probe, require


def android_devices(personas, errors):
    sdk = Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or
               Path.home() / "Library/Android/sdk")
    for tool, pattern in (("adb", "platform-tools/adb"), ("emulator", "emulator/emulator"),
                          ("aapt2", "build-tools/*/aapt2")):
        if not shutil.which(tool) and not any(shutil.which(str(path)) for path in sdk.glob(pattern)):
            errors.append(f"Install {tool} via Android SDK Manager and check ANDROID_HOME.")
    avd = sdk / "cmdline-tools/latest/bin/avdmanager"
    inventory = probe(str(avd) if avd.is_file() else "avdmanager", "list", "device", "-c")
    if inventory is None:
        errors.append("Cannot run avdmanager list device -c. Check SDK Command-line Tools, Java and ANDROID_HOME.")
    for p in personas:
        pid, device = p["id"], p["device"]
        profile, api = device["profile"], device["android_api"]
        if inventory is not None and profile not in inventory.splitlines():
            errors.append(f"{pid}: missing profile {profile}. Check avdmanager list device -c.")
        image = sdk / f"system-images/android-{api}/google_apis/arm64-v8a/system.img"
        if not image.is_file() or not os.access(image, os.R_OK) or not image.stat().st_size:
            errors.append(f"{pid}: install system-images;android-{api};google_apis;arm64-v8a in SDK Manager.")
        print(f"  {pid}: {profile}, Android API {api}")


def ios_devices(personas, errors):
    require(["axe"], errors, "Install AXe for Simulator gestures and add to PATH")
    inventory = probe("xcrun", "simctl", "list", "-j", "runtimes")
    try:
        matches: dict[tuple[str, int], tuple[int, ...]] = {}
        for runtime in json.loads(inventory or "{}")["runtimes"]:
            if runtime["isAvailable"] is not True or ".SimRuntime.iOS-" not in runtime["identifier"]:
                continue
            if "arm64" not in runtime.get("supportedArchitectures", ["arm64"]):
                continue
            version = tuple(map(int, runtime["version"].split(".")))
            for device_type in runtime["supportedDeviceTypes"]:
                key = (device_type["name"], version[0])
                matches[key] = max(matches.get(key, ()), version)
    except (ValueError, KeyError, TypeError, AttributeError):
        errors.append("Cannot list simulators. Select Xcode and check xcrun simctl list runtimes.")
        return
    for p in personas:
        pid, device = p["id"], p["device"]
        model, major = device["simulator"], device["ios"]
        match = matches.get((model, major))
        if match:
            print(f"  {pid}: {model}, iOS {'.'.join(map(str, match))}")
        else:
            errors.append(f"{pid}: install an iOS {major} runtime supporting {model} in Xcode Settings.")
