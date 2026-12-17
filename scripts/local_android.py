"""Provision one disposable Android emulator for a local persona run."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import traceback

from local_build import prebuilt
from local_devices import NETWORK_DELAY
from local_mission import LocalMission, summarize
from local_tools import INTERRUPTS, android_sdk, tool_environment


class SetupError(Exception):
    """Only fixed guidance is safe to show outside the private results."""


class Emulator:
    def __init__(self, tools, work, log):
        self.tools = tools
        self.work = work
        self.log = log
        self.name = "tester_" + secrets.token_hex(10)
        self.env = tool_environment()
        avds = work / "avd"
        avds.mkdir()
        self.env.update(ANDROID_HOME=str(android_sdk()), ANDROID_AVD_HOME=str(avds))

    def command(self, *args, timeout=30, input=None):
        result = subprocess.run(args, env=self.env, input=input, stdout=subprocess.PIPE,
                                stderr=self.log, timeout=timeout)
        self.log.write(result.stdout)
        result.check_returncode()
        return result.stdout.decode("utf-8", "replace").strip()

    def adb(self, *args, timeout=30):
        if self.process.poll() is not None:
            raise SetupError("Android emulator exited unexpectedly.")
        return self.command(self.tools["adb"], "-s", self.serial, *args, timeout=timeout)

    def boot(self, api):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            try:
                if self.adb("shell", "getprop", "sys.boot_completed", timeout=5) == "1":
                    break
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                pass  # adb is still connecting or restarting.
            time.sleep(1)
        else:
            raise SetupError("Timed out waiting for Android to boot.")
        if (self.adb("emu", "avd", "name").splitlines()[:1] != [self.name]
                or self.adb("shell", "getprop", "ro.build.version.sdk") != str(api)
                or self.adb("shell", "getprop", "ro.product.cpu.abi") != "arm64-v8a"):
            raise SetupError("Cannot verify the assigned Android emulator, API level and arm64 image.")

    @contextmanager
    def start(self, device, package):
        self.command(self.tools["avdmanager"], "create", "avd", "--name", self.name,
                     "--package", package, "--device", device["profile"], input=b"no\n", timeout=90)
        # Let the emulator reserve both ports. Never select a device from adb's inventory.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(1)
            args = [self.tools["emulator"], "-avd", self.name, "-no-window", "-no-snapshot",
                    "-noaudio", "-no-boot-anim", "-report-console", f"tcp:{listener.getsockname()[1]}"]
            self.process = subprocess.Popen(args, env=self.env, stdin=subprocess.DEVNULL,
                                            stdout=self.log, stderr=self.log, start_new_session=True)
            try:
                for _ in range(60):
                    if self.process.poll() is not None:
                        raise SetupError("Android emulator exited during startup.")
                    try:
                        connection, _ = listener.accept()
                        break
                    except socket.timeout:
                        continue
                else:
                    raise SetupError("Timed out waiting for the emulator console.")
                with connection:
                    connection.settimeout(5)
                    port = connection.makefile("rb").read(6)
                if not re.fullmatch(rb"[0-9]{4,5}", port):
                    raise SetupError("Invalid emulator console port.")
                self.serial = "emulator-" + port.decode()
                self.boot(device["android_api"])
                yield
            finally:
                self.stop()

    def stop(self):
        # A first Ctrl-C during shutdown must not skip the wait or forced cleanup.
        previous = signal.pthread_sigmask(signal.SIG_BLOCK, INTERRUPTS)
        try:
            if self.process.poll() is None:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                    self.process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(self.process.pid, signal.SIGKILL)
                    self.process.wait()
                except ProcessLookupError:
                    self.process.wait()
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)

    def tester_environment(self):
        return dict(ANDROID_SERIAL=self.serial, ECR_REAL_ADB=self.tools["adb"], ECR_AVD_NAME=self.name)

    def root(self):
        self.adb("root")
        self.adb("wait-for-device")
        if self.adb("shell", "id", "-u") != "0":
            raise SetupError("Use a Google APIs or default Android image that allows adb root.")

    def block(self, hosts):
        # A bind mount lives only in this disposable guest. Keep localhost entries.
        path = "/system/etc/hosts"
        guest = "/data/local/tmp/tester-hosts"
        local = self.work / "hosts"
        try:
            self.root()
            original = self.adb("shell", "cat", path)
            entries = "".join(f"127.0.0.1 {host}\n::1 {host}\n" for host in hosts)
            local.write_text(original + "\n" + entries, encoding="utf-8")
            self.adb("push", str(local), guest)
            self.adb("shell", "chmod", "644", guest)
            self.adb("shell", "chcon", "u:object_r:system_file:s0", guest)
            self.adb("shell", "mount", "-o", "bind", guest, path)
            for host in hosts:
                for ping, address in (("ping", "127.0.0.1"), ("ping6", "::1")):
                    reply = self.adb("shell", ping, "-c", "1", "-W", "1", host)
                    if not re.match(rf"PING {re.escape(host)}\s*\({re.escape(address)}\)", reply):
                        raise SetupError("Could not verify a requested host block. App launch cancelled.")
        except subprocess.SubprocessError as error:
            raise SetupError("Could not apply or verify host blocks. Use a rootable Google APIs image.") from error

    def launch(self, persona, apk, app_id, hosts):
        device = persona["device"]

        def shell(*args):
            return self.adb("shell", *args)

        locale = shell("getprop", "persist.sys.locale") or shell("getprop", "ro.product.locale")
        if locale != persona["locale"]:
            self.root()
            shell("setprop", "persist.sys.locale", persona["locale"])
            self.adb("reboot")
            self.boot(device["android_api"])
            if shell("getprop", "persist.sys.locale") != persona["locale"]:
                raise SetupError("Cannot verify the persona's Android language.")
        shell("input", "keyevent", "82")
        for setting in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
            shell("settings", "put", "global", setting, "0.0")
        shell("settings", "put", "system", "font_scale", str(device["font_scale"]))
        shell("cmd", "uimode", "night", "yes" if device["theme"] == "dark" else "no")
        if device.get("increase_contrast"):
            shell("settings", "put", "secure", "high_text_contrast_enabled", "1")
        lat, lon = persona["geo"]
        self.adb("emu", "geo", "fix", str(lon), str(lat))
        if hosts:
            self.block(hosts)
        if device.get("network"):
            delay = NETWORK_DELAY[device["network"]]
            self.adb("emu", "network", "speed", "edge")
            self.adb("emu", "network", "delay", delay)
        self.adb("install", "-g", str(apk), timeout=120)
        # Monkey can refuse a device without physical system keys. Resolve the
        # launcher first because an implicit MAIN intent need not match a non-default activity.
        intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
        resolved = shell("cmd", "package", "resolve-activity", "--brief", *intent, "-p", app_id)
        component = resolved.rpartition("\n")[-1]
        if not re.fullmatch(rf"{re.escape(app_id)}/\.?[A-Za-z_$][A-Za-z0-9_.$]*", component):
            raise SetupError("Could not resolve a launcher activity for the installed APK.")
        # adb shell joins its arguments. Quote nested activity names containing '$'.
        started = shell("am", "start", "-W", *intent, "-n", shlex.quote(component))
        if "Status: ok" not in started.splitlines():
            raise SetupError("Android could not start the APK's launcher activity. Check the saved device.log.")
        time.sleep(2)
        focus = shell("dumpsys", "window")
        if not any("mCurrentFocus=Window{" in line and f" {app_id}/" in line for line in focus.splitlines()):
            raise SetupError("Could not verify the APK's package in the foreground.")


def run_android(root, args, persona, tools, package):
    runs = root / "runs"
    runs.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="local-", dir=runs))
    results = run / persona["id"] / "results"
    results.mkdir(parents=True)
    print(f"Private results: runs/{run.name}/", flush=True)
    with (results / "device.log").open("wb", buffering=0) as log:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                emulator = Emulator(tools, work, log)
                apk = work / "app.apk"
                shutil.copyfile(args.apk_path, apk)
                app_id = emulator.command(tools["aapt2"], "dump", "packagename", str(apk))
                if not prebuilt(apk, "android") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", app_id):
                    raise SetupError("Cannot verify the Android APK and its package name.")
                with emulator.start(persona["device"], package):
                    emulator.launch(persona, apk, app_id, args.block_hosts)
                    mission = LocalMission(root, work, results, args)
                    mission.android(persona, emulator.tester_environment(), app_id)
            summarize(root, run, log)
        except SetupError as error:
            print(error)
            return 1
        except Exception:
            log.write(traceback.format_exc().encode())
            print("Android run failed. Check the saved device.log.")
            return 1
    return 0
