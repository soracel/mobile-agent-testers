"""Per-persona limits shared by Actions planning, local checks and the runner."""
import os
import re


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
    if hosted and minutes >= 360:
        errors.append("Set CODEX_TIMEOUT_MINUTES below the 360-minute hosted job limit. Allow time for setup and upload.")
    elif minutes * 60 > 2**31 - 1:
        errors.append("CODEX_TIMEOUT_MINUTES exceeds the mission timer's range.")
    return actions, minutes
