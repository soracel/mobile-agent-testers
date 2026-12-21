"""Provision one disposable arm64 Simulator for a local persona run."""
from contextlib import contextmanager
import json
from pathlib import Path
import plistlib
import re
import secrets
import subprocess
import tempfile
import time

from local_build import PreparedApp
from local_devices import SimulatorTarget
from local_mission import LocalMission, SetupError
from local_tools import defer_interrupts, probe, tool_environment


def host_blocked(host):
    # Simulator uses the Mac's resolver. Accept only existing overrides for
    # both address families. A failed lookup is not evidence of a block.
    answer = probe("dscacheutil", "-q", "host", "-a", "name", host)
    allowed = {"name": (host,), "ip_address": ("127.0.0.1", "0.0.0.0"), "ipv6_address": ("::1", "::")}
    seen = set()
    for line in (answer or "").splitlines():
        if not line.strip():
            continue
        field, _, value = line.partition(":")
        if value.strip() not in allowed.get(field, ()):
            return False
        seen.add(field)
    return seen == allowed.keys()


class Simulator:
    def __init__(self, log):
        self.log = log
        self.env = tool_environment()

    def simctl(self, *args, timeout: float = 30):
        result = subprocess.run(["xcrun", "simctl", *args], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=self.log, timeout=timeout, check=True)
        return result.stdout.decode().strip()

    def find_created(self, name):
        # The inventory can lag creation. Filter in memory because simctl's
        # name filter can miss exact matches. Never save other device details.
        for delay in (0, 0.5, 1):
            time.sleep(delay)
            try:
                inventory = json.loads(self.simctl("list", "-j", "devices"))["devices"]
                owned = [(r, d) for r, devices in inventory.items() for d in devices if d["name"] == name]
            except (subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
                continue
            if len(owned) == 1:
                return owned[0]
        raise SetupError("Cannot identify the new Simulator. Check Xcode for the name saved in device.log.")

    def create(self, target):
        name = "tester_" + secrets.token_hex(10)
        self.log.write(f"Simulator: {name}\n".encode())
        try:
            created = self.simctl("create", name, target.device_type, target.runtime, timeout=90)
        finally:
            # Even a failed create may leave a device that we must delete.
            runtime, device = self.find_created(name)
            if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", device["udid"]):
                raise SetupError("Invalid Simulator identifier.")
            self.udid = device["udid"]
        if created != self.udid or runtime != target.runtime or device["deviceTypeIdentifier"] != target.device_type:
            raise SetupError("Cannot verify the new Simulator identifier, model and runtime.")

        self.data = Path.home().resolve() / "Library/Developer/CoreSimulator/Devices" / self.udid / "data"
        if device["state"] != "Shutdown" or Path(device["dataPath"]).resolve() != self.data:
            raise SetupError("Cannot verify the new Simulator's state and data directory.")

    @contextmanager
    def start(self, target: SimulatorTarget, persona):
        self.udid = ""
        try:
            with defer_interrupts():
                self.create(target)
            self.configure(persona)
            yield
        finally:
            if self.udid:
                with defer_interrupts():
                    try:
                        self.simctl("shutdown", self.udid, timeout=60)
                    except subprocess.SubprocessError:
                        pass  # Already shut down or interrupted before boot.
                    self.simctl("delete", self.udid, timeout=60)

    def boot(self):
        # On a cold Simulator, even the initial boot request can take minutes.
        # Share one startup budget with the subsequent readiness check.
        timeout = 5 * 60
        deadline = time.monotonic() + timeout
        try:
            self.simctl("boot", self.udid, "--arch=arm64", timeout=timeout)
            self.simctl("bootstatus", self.udid, timeout=max(0, deadline - time.monotonic()))
        except subprocess.CalledProcessError as error:
            raise SetupError(f"simctl {error.cmd[2]} failed (exit {error.returncode}). "
                             "Check the startup error in device.log and try the selected runtime in Xcode.") from error
        except subprocess.TimeoutExpired as error:
            self.log.write(f"simctl {error.cmd[2]} timed out during Simulator startup.\n".encode())
            if error.output:
                self.log.write(error.output + b"\n")
            raise SetupError("Simulator startup timed out after 5 minutes. Check the saved device.log.") from error

    def configure(self, persona):
        # Seed this device before first boot. Spawning defaults repeatedly
        # during startup can stall, and changing the locale live needs a reboot.
        folder = self.data / "Library/Preferences"
        if not self.data.is_dir() or folder.resolve() != folder:
            raise SetupError("Cannot verify the new Simulator's preferences directory.")
        folder.mkdir(parents=True, exist_ok=True)

        def update(domain, **values):
            path = folder / (domain + ".plist")
            if path.is_symlink():
                raise SetupError("Unexpected Simulator preferences link.")
            prefs = plistlib.loads(path.read_bytes()) if path.exists() else {}
            prefs.update(values)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
                plistlib.dump(prefs, temp, fmt=plistlib.FMT_BINARY)
            Path(temp.name).replace(path)

        device = persona["device"]
        locale = persona["locale"]
        keyboard = "en_US@sw=QWERTY;hw=US"  # AXe sends US key codes.
        update(".GlobalPreferences", AppleLanguages=[locale], AppleLocale=locale.replace("-", "_"),
               AppleKeyboards=[keyboard])
        tips = dict(DidShowContinuousPathIntroduction=True, KeyboardDidShowProductivityTutorial=True,
                    DidShowGestureKeyboardIntroduction=True)
        update("com.apple.Preferences", KeyboardLastUsed=keyboard, KeyboardAutocapitalization=False,
               KeyboardAutocorrection=False, KeyboardPrediction=False, KeyboardCheckSpelling=False, **tips)
        update("com.apple.keyboard.preferences", **tips)
        self.boot()
        self.simctl("ui", self.udid, "appearance", device["theme"])
        self.simctl("ui", self.udid, "content_size", device["text_size"])
        self.simctl("ui", self.udid, "increase_contrast", "enabled" if device.get("increase_contrast") else "disabled")
        self.simctl("location", self.udid, "set", ",".join(map(str, persona["geo"])))
        # Applying the display settings can reset ReduceMotionEnabled on first boot.
        if device.get("reduce_motion"):
            self.simctl("spawn", self.udid, "defaults", "write", "com.apple.Accessibility",
                        "ReduceMotionEnabled", "-bool", "true", timeout=120)

    def launch(self, bundle):
        launched = self.simctl("launch", self.udid, bundle, timeout=120)
        match = re.fullmatch(rf"{re.escape(bundle)}: ([1-9][0-9]*)", launched)
        if not match:
            raise SetupError("Cannot verify the Simulator app's launch identifier.")
        # On first boot AXe can lag simctl launch by tens of seconds. Require
        # the launched process to own the foreground without saving another app's UI.
        pid = int(match[1])
        timeout = 90
        deadline = time.monotonic() + timeout
        reason = "AXe was unavailable"
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                output = subprocess.check_output(["axe", "describe-ui", "--udid", self.udid], env=self.env,
                                                 stdin=subprocess.DEVNULL, stderr=self.log, timeout=min(15, remaining))
                tree = json.loads(output)
                root = tree[0] if isinstance(tree, list) and tree else tree
                if (not isinstance(root, dict) or root.get("type") != "Application"
                        or type(root.get("pid")) is not int):
                    reason = "AXe did not identify a foreground app"
                elif root["pid"] == pid:
                    return
                else:
                    reason = "AXe reported a different foreground process"
            except subprocess.TimeoutExpired:
                reason = "AXe timed out"
            except (ValueError, subprocess.SubprocessError):
                reason = "AXe could not read the interface"
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
        raise SetupError(f"Cannot verify the launched app in the foreground after {timeout} seconds. {reason}.")


def run_ios(mission: LocalMission, persona, log, *, app: PreparedApp, target: SimulatorTarget):
    simulator = Simulator(log)
    with simulator.start(target, persona):
        simulator.simctl("install", simulator.udid, str(app.path), timeout=120)
        if not all(host_blocked(host) for host in mission.args.block_hosts):
            raise SetupError("Could not verify existing IPv4 and IPv6 host blocks. App launch cancelled.")
        simulator.launch(app.identifier)
        device = persona["device"]
        settings = (f"Device: {device['simulator']}, iOS {target.release}, text size {device['text_size']}, "
                    f"theme {device['theme']}, language {persona['locale']}.")
        if device.get("increase_contrast"):
            settings += " Increase contrast on."
        if device.get("reduce_motion"):
            settings += " Reduce motion on."
        mission.test(persona, {"UDID": simulator.udid}, app.identifier, settings)
