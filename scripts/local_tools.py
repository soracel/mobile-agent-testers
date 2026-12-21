"""Host tools and process controls for the local launcher."""
from contextlib import contextmanager
import importlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
from typing import Optional

INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


@contextmanager
def defer_interrupts():
    """Finish acquiring or releasing an owned device before unwinding."""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, INTERRUPTS)
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@contextmanager
def temporary_workspace():
    tmp = tempfile.TemporaryDirectory()
    try:
        yield Path(tmp.name)
    finally:
        with defer_interrupts():
            tmp.cleanup()


@contextmanager
def prevent_idle_sleep(log):
    """Keep macOS awake during a run without keeping the display on."""
    try:
        # Bind the assertion to this launcher even if it exits without cleanup.
        guard = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())],
                                 env=tool_environment(), start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log)
    except OSError:
        print("Could not prevent idle sleep. Keep the Mac awake during the run.", flush=True)
        yield
        return
    print("Keep the lid open during the run. You can lock the screen.", flush=True)
    try:
        yield
    finally:
        with defer_interrupts():
            guard.terminate()
            try:
                guard.wait(timeout=2)
            except subprocess.TimeoutExpired:
                guard.kill()
                guard.wait()


def android_sdk() -> Path:
    return Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or
                Path.home() / "Library/Android/sdk")


def read_text(path):
    try:
        if path and path.is_file():
            return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        pass
    return ""


def installed(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.R_OK) and path.stat().st_size > 0
    except OSError:
        return False


def check_host(errors):
    if probe("uname", "-sm") != "Darwin arm64":
        errors.append("Run in a native arm64 terminal on Apple Silicon macOS.")
    try:
        importlib.import_module("PIL.Image")
    except (ImportError, OSError):
        errors.append("Install Pillow in this Python environment for screenshots.")


def require(tools, errors, hint="Install or add to PATH"):
    missing = [name for name in tools if not shutil.which(name)]
    if missing:
        errors.append(f"{hint}: {', '.join(missing)}.")


def tool_environment():
    return {k: os.environ[k] for k in ("PATH", "HOME", "USER", "TMPDIR", "JAVA_HOME",
                                       "ANDROID_HOME", "ANDROID_SDK_ROOT", "DEVELOPER_DIR")
            if k in os.environ}


def probe(*command: str, cwd: Optional[Path] = None) -> Optional[str]:
    """Run a local inventory query. Keep credentials and raw diagnostics out of other tools."""
    env = tool_environment()
    if command[0] == "dotnet":
        env.update(DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true")
    try:
        return subprocess.run(command, cwd=cwd, env=env, check=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
