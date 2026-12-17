"""Read installed device inventories without creating an emulator or simulator."""
import json
import re
import shutil

from color_filter import FILTERS
from local_tools import android_sdk, installed, probe, require

NETWORK_DELAY = {"slow": "edge", "flaky": "500:3000"}


def valid_android_persona(p):
    # IDs become result paths. adb shell joins its arguments before parsing them.
    d = p.get("device")
    geo = p.get("geo")
    return (isinstance(d, dict) and re.fullmatch(r"[a-zA-Z0-9_-]+", p["id"])
            and all(isinstance(p.get(k), str) and p[k].strip() for k in ("profile", "goal"))
            and isinstance(d.get("name"), str) and isinstance(d.get("profile"), str)
            and re.fullmatch(r"[A-Za-z0-9_ .-]+", d["profile"])
            and type(d.get("android_api")) is int and d["android_api"] > 0
            and isinstance(p.get("locale"), str) and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*", p["locale"])
            and isinstance(geo, list) and len(geo) == 2
            and all(type(n) in (float, int) and abs(n) <= bound for n, bound in zip(geo, (90, 180)))
            and type(d.get("font_scale")) in (float, int) and 0 < d["font_scale"] < float("inf")
            and d.get("theme") in ("light", "dark") and isinstance(d.get("increase_contrast", False), bool)
            and d.get("network") in (None, "", *NETWORK_DELAY)
            and d.get("color_filter") in (None, "", *FILTERS))


def android_devices(personas, errors):
    sdk = android_sdk()
    tools = {}
    for tool, pattern in (("adb", "platform-tools/adb"), ("emulator", "emulator/emulator"),
                          ("aapt2", "build-tools/*/aapt2"), ("avdmanager", "cmdline-tools/latest/bin/avdmanager")):
        candidates = sorted(sdk.glob(pattern), reverse=True)
        path = next((str(p) for p in candidates if shutil.which(str(p))), None) or shutil.which(tool)
        if not path:
            errors.append(f"Install {tool} via Android SDK Manager and check ANDROID_HOME.")
        else:
            tools[tool] = path
    inventory = probe(tools.get("avdmanager", "avdmanager"), "list", "device", "-c")
    if inventory is None:
        errors.append("Cannot run avdmanager list device -c. Check SDK Command-line Tools, Java and ANDROID_HOME.")
    packages = {}
    for p in personas:
        if not valid_android_persona(p):
            errors.append("Check the Android persona's ID, profile, goal, device, locale and location in personas.json.")
            continue
        pid, device = p["id"], p["device"]
        profile, api = device["profile"], device["android_api"]
        if inventory is not None and profile not in inventory.splitlines():
            errors.append(f"{pid}: missing profile {profile}. Check avdmanager list device -c.")
        images = sdk / f"system-images/android-{api}"
        for tag in ("google_apis", "default", "google_apis_playstore"):
            if installed(images / tag / "arm64-v8a/system.img"):
                packages[pid] = f"system-images;android-{api};{tag};arm64-v8a"
                break
        else:
            errors.append(f"{pid}: install system-images;android-{api};google_apis;arm64-v8a in SDK Manager.")
        print(f"  {pid}: {profile}, Android API {api}")
    return tools, packages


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
