"""Per-persona limits shared by Actions planning, local checks and the runner."""
import os
import re
import time

HOSTED_MINUTES = 360
SETUP_MINUTES = 15
UPLOAD_MINUTES = 15


def seconds_before_upload():
    started = os.environ.get("CODEX_JOB_STARTED")
    if not started:
        return float("inf")
    return int(started) + (HOSTED_MINUTES - UPLOAD_MINUTES) * 60 - time.time()


def budgets(errors: list[str], *, hosted=False) -> tuple[int, int]:
    def positive(name, default):
        raw = os.environ.get(name, str(default))
        if hosted and raw == "":  # Unset repository variables expand to empty strings.
            return default
        if re.fullmatch(r"[1-9][0-9]*", raw):
            try:
                return int(raw)
            except ValueError:  # Too many digits for Python's integer parser.
                pass
        errors.append(f"Set {name} to a positive whole number or unset it for {default}.")
        return default

    actions = positive("CODEX_MAX_ACTIONS", 40)
    minutes = positive("CODEX_TIMEOUT_MINUTES", 20)
    if hosted:
        maximum = HOSTED_MINUTES - SETUP_MINUTES - UPLOAD_MINUTES
        if minutes > maximum:
            errors.append(f"Set CODEX_TIMEOUT_MINUTES to at most {maximum} to leave time for setup and upload.")
        elif minutes * 60 > seconds_before_upload():
            errors.append("Reduce CODEX_TIMEOUT_MINUTES or retry. Too little job time remains for the mission and upload.")
    elif minutes * 60 > 2**31 - 1:
        errors.append("CODEX_TIMEOUT_MINUTES exceeds the mission timer's range.")
    return actions, minutes
