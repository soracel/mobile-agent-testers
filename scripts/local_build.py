"""Check local inputs, then prepare one app per platform for a local run."""
from dataclasses import dataclass
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import subprocess
from typing import Optional
import zipfile

from local_devices import DeviceSelection
from local_mission import SetupError
from local_tools import android_sdk, installed, probe, read_text, require, tool_environment

DETECT = Path(__file__).resolve().parent / "build/detect.sh"


@dataclass(frozen=True)
class AppInput:
    platform: str
    path: Path
    command: Optional[str]


@dataclass(frozen=True)
class PreparedApp:
    path: Path
    identifier: str


def valid_apk(path):
    try:
        if path.suffix != ".apk" or not path.is_file():
            return False
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            abis = {name.split("/")[1] for name in names if name.startswith("lib/") and name.endswith(".so")}
            return "AndroidManifest.xml" in names and (not abis or "arm64-v8a" in abis)
    except (OSError, ValueError, TypeError, zipfile.BadZipFile):
        return False


def simulator_bundle_id(path, version):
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
    fields = [line.split() for line in (build or "").splitlines()]
    if ["platform", "IOSSIMULATOR"] not in fields:
        return None
    minimums = [info.get("MinimumOSVersion", "0")]
    minimums.extend(" ".join(line[1:]) for line in fields if line[:1] == ["minos"])
    for minimum in minimums:
        if not isinstance(minimum, str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){0,2}", minimum):
            return None
        if version and tuple(map(int, minimum.split("."))) > version + (0, 0):
            return None
    return bundle


def check_builds(args, devices: DeviceSelection, errors):
    needs_project = False
    automatic = []
    inputs = []
    for selected, platform, command, path, flag, suffix in (
        (devices.android, "android", args.android_build, args.apk_path, "--apk-path", ".apk"),
        (devices.ios, "ios", args.ios_build, args.ios_app_path, "--ios-app-path", ".app"),
    ):
        if not selected:
            if args.command == "run" and (command is not None or path):
                errors.append(f"Select --{platform} personas or omit the {platform} build and artifact options.")
            continue
        if path:
            inputs.append(AppInput(platform, path, command))
        if command is not None:
            needs_project = True
            if not command.strip():
                errors.append(f"Supply a command for --{platform}-build or omit it.")
            if not path or path.is_absolute() or ".." in path.parts or path.suffix != suffix:
                errors.append(f"With --{platform}-build, set {flag} to a project-relative {suffix} output.")
        elif path is None:
            if args.command == "run":
                errors.append(f"Supply {flag} for a prebuilt app or pair it with --{platform}-build.")
            else:
                needs_project = True
                automatic.append(platform)
        else:
            try:
                verify_app(platform, path, devices)
            except SetupError as error:
                errors.append(str(error))
    if any(app.command for app in inputs):
        require(["bash"], errors, "Add Bash to PATH for custom builds")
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
    return inputs


def verify_app(platform, path, devices: DeviceSelection):
    if platform == "android":
        info = ""
        if valid_apk(path) and "aapt2" in devices.tools:
            info = probe(devices.tools["aapt2"], "dump", "badging", str(path.absolute())) or ""
        package = re.search(r"^package: name='([A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+)'", info, re.M)
        if not package:
            raise SetupError("Supply a readable arm64-compatible Android APK with a valid package using --apk-path.")
        # Older Android Build Tools label the minimum simply sdkVersion.
        minimum = re.search(r"^(?:minSdkVersion|sdkVersion):'([^']*)'", info, re.M)
        api = devices.oldest_api
        if minimum and api and (not re.fullmatch(r"[0-9]{1,5}", minimum[1]) or int(minimum[1]) > api):
            raise SetupError(f"Supply an APK compatible with Android API {api} using --apk-path.")
        identifier = package[1]
    else:
        identifier = simulator_bundle_id(path, devices.oldest_ios)
        if not identifier:
            raise SetupError("Supply a readable arm64 iOS Simulator .app compatible with the selected runtimes "
                             "using --ios-app-path.")
        check_links(path, strict=True)
    return PreparedApp(path, identifier)


def check_links(folder, *, strict=False):
    # Preserve internal relative links (for example, framework bundles), but
    # never let a snapshot point back into the checkout or another platform.
    try:
        root = folder.resolve()
        for current, dirs, files in os.walk(root):
            for name in dirs + files:
                path = Path(current) / name
                if path.is_symlink() and not path.resolve(strict=strict).is_relative_to(root):
                    raise SetupError("Use relative links that stay inside the project or app bundle.")
    except (OSError, RuntimeError) as error:
        raise SetupError("Check for broken or cyclic links in the project or app bundle.") from error


def snapshot(project, destination, runs):
    # TMPDIR can itself be under --app-dir. Do not copy this run into itself,
    # other private results, or Git metadata pointing to a live worktree.
    excluded = {runs.resolve(), destination.parent.resolve()}

    def ignore(directory, names):
        return [name for name in names if name == ".git" or Path(directory) / name in excluded]

    shutil.copytree(project.resolve(), destination, symlinks=True, ignore=ignore)
    check_links(destination)


def custom_build(app, folder, run):
    output = folder / app.path
    # A successful command must not silently select an old build copied
    # from the checkout. Only clear the declared output in this copy.
    if output.is_symlink() or output.is_file():
        output.unlink()
    elif output.is_dir():
        shutil.rmtree(output)
    name = f"build-{app.platform}.log"
    with (run / name).open("wb") as log:
        with subprocess.Popen(["bash", "-c", app.command], cwd=folder, env=tool_environment(),
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              start_new_session=True) as process:
            try:
                if process.wait():
                    raise SetupError(f"{app.platform} build failed. Check the saved {name}.")
            finally:
                # A shell can leave children writing to the copy after it exits.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    if not output.resolve().is_relative_to(folder.resolve()):
        raise SetupError("Choose a build output inside the temporary project.")
    return output


def prepare_apps(project, inputs, work, run, devices):
    apps = {}
    builds = []
    for app in inputs:
        if app.command:
            builds.append(app)
        else:
            if app.platform == "android":
                path = shutil.copyfile(app.path, work / "app.apk")
            else:
                path = shutil.copytree(app.path, work / "Test.app", symlinks=True)
            apps[app.platform] = verify_app(app.platform, path, devices)

    # The first platform's copy is also the snapshot. Finish copying it for
    # the other platform before either command can change any project files.
    if builds:
        source = work / builds[0].platform
        snapshot(project, source, run.parent)
        for app in builds[1:]:
            snapshot(source, work / app.platform, run.parent)
    for app in builds:
        output = custom_build(app, work / app.platform, run)
        apps[app.platform] = verify_app(app.platform, output, devices)
    return apps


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
