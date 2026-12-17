"""Check project and artifact inputs without running project code."""
import os
from pathlib import Path
import plistlib
import re
import zipfile

from local_tools import android_sdk, installed, probe, read_text, require

DETECT = Path(__file__).resolve().parent / "build/detect.sh"


def prebuilt(path, platform):
    try:
        if platform == "android":
            if path.suffix != ".apk" or not path.is_file():
                return False
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                abis = {name.split("/")[1] for name in names if name.startswith("lib/") and name.endswith(".so")}
                return "AndroidManifest.xml" in names and (not abis or "arm64-v8a" in abis)
        return simulator_bundle_id(path) is not None
    except (OSError, ValueError, TypeError, zipfile.BadZipFile):
        return False


def simulator_bundle_id(path):
    """Return the launch identifier only for an executable arm64 Simulator app."""
    if path.suffix != ".app" or not path.is_dir():
        return None
    try:
        info = plistlib.loads((path / "Info.plist").read_bytes())
    except Exception:
        # plistlib can propagate arbitrary XML or field conversion errors, including AttributeError.
        return None
    if not isinstance(info, dict):
        return None
    bundle = info.get("CFBundleIdentifier")
    binary = info.get("CFBundleExecutable")
    platforms = info.get("CFBundleSupportedPlatforms")
    if (not isinstance(bundle, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)*", bundle)
            or not isinstance(binary, str) or not binary or binary != Path(binary).name
            or not isinstance(platforms, list) or "iPhoneSimulator" not in platforms):
        return None
    executable = (path / binary).absolute()
    if not installed(executable) or not os.access(executable, os.X_OK):
        return None
    build = probe("xcrun", "vtool", "-arch", "arm64", "-show-build", str(executable))
    if any(line.split() == ["platform", "IOSSIMULATOR"] for line in (build or "").splitlines()):
        return bundle
    return None


def check_builds(args, android, ios, errors):
    needs_project = False
    automatic = []
    for selected, platform, command, path, flag, suffix in (
        (android, "android", args.android_build, args.apk_path, "--apk-path", ".apk"),
        (ios, "ios", args.ios_build, args.ios_app_path, "--ios-app-path", ".app"),
    ):
        if not selected:
            continue
        if command is not None:
            needs_project = True
            if not command.strip():
                errors.append(f"Supply a command for --{platform}-build or omit it.")
            if not path or path.is_absolute() or ".." in path.parts or path.suffix != suffix:
                errors.append(f"With --{platform}-build, set {flag} to a project-relative {suffix} output.")
        elif path is None:
            needs_project = True
            automatic.append(platform)
        elif not prebuilt(path, platform):
            kind = "arm64-compatible Android APK" if platform == "android" else "arm64 iOS Simulator .app"
            errors.append(f"Supply a readable prebuilt {kind} with {flag}.")
    if "android" in automatic:
        require(["java", "javac"], errors, "Install a JDK and add these tools to PATH")
        if not any(installed(p) for p in android_sdk().glob("platforms/android-*/android.jar")):
            errors.append("Install the project's Android SDK Platform in SDK Manager for compilation.")
    if "ios" in automatic:
        require(["xcodebuild"], errors, "Select Xcode and add to PATH")
    if needs_project and not (args.app_dir.is_dir() and os.access(args.app_dir, os.R_OK | os.X_OK)):
        errors.append("Set --app-dir to a readable project directory.")
    elif automatic:
        check_automatic(args.app_dir, automatic, errors)


def check_automatic(project, platforms, errors):
    framework = probe("bash", str(DETECT), cwd=project)
    if not framework:
        errors.append("Check Bash and project access for scripts/build/detect.sh.")
        return
    tools: set[str] = set()
    needs_native_project = framework in ("native", "kmp", "react-native", "capacitor")
    if framework in ("expo", "react-native", "capacitor", "nativescript"):
        tools.update(("node", "npm"))
        if not (project / "package.json").is_file():
            errors.append(f"Include package.json in the {framework} project.")
    if framework in ("expo", "capacitor"):
        tools.add("npx")
    if framework == "nativescript":
        tools.add("ns")
    if framework == "flutter":
        tools.add("flutter")
    if framework == "maui":
        inventory = probe("dotnet", "workload", "list", cwd=project)
        workloads = {line.split()[0] for line in (inventory or "").splitlines() if line.strip()}
        projects = "\n".join(read_text(path) for path in project.glob("*.csproj"))
        for platform in platforms:
            if not re.search(rf"net[0-9.]+-{platform}", projects):
                errors.append(f"Include a net<version>-{platform} target in the MAUI .csproj file.")
            if "maui" not in workloads and f"maui-{platform}" not in workloads:
                errors.append(f"Check dotnet workload list and install the maui-{platform} workload.")
    if "android" in platforms and needs_native_project:
        wrappers = ["android/gradlew"]
        if framework in ("native", "kmp"):
            wrappers.append("gradlew")
        if not any((project / p).is_file() for p in wrappers):
            errors.append(f"Include {' or '.join(wrappers)} for Android or set --android-build.")
    if "ios" in platforms:
        if framework in ("expo", "react-native", "flutter", "nativescript") or any(
            (project / p).is_file() for p in ("Podfile", "ios/Podfile", "ios/App/Podfile")
        ):
            tools.add("pod")
        if needs_native_project:
            folder = project / {"react-native": "ios", "capacitor": "ios/App"}.get(framework, ".")
            patterns = ["*.xcodeproj", "*.xcworkspace", "*/*.xcodeproj", "*/*.xcworkspace"]
            if framework == "kmp":
                patterns.append("*/*/*.xcodeproj")
                if "android" not in platforms:
                    tools.update(("java", "javac"))
            if not any(path.is_dir() for pattern in patterns for path in folder.glob(pattern)):
                errors.append("Include an iOS .xcodeproj or .xcworkspace in the project or set --ios-build.")
    require(sorted(tools), errors, f"Install or add these {framework} tools to PATH")
