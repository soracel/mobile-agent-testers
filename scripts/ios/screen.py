"""Screenshot of the iOS simulator + visible elements (AXe accessibility tree).
Usage: python3 scripts/ios/screen.py <dir> <NN>
The PNG is resized to the screen size in POINTS, so a position read on the
image goes straight to `bash scripts/ios/gesture.sh tap X Y`. Also warns
when the app is no longer running or a crash report just appeared, and prints an
accessibility check (controls with no name, touch targets under 44 pt)."""
import json, os, subprocess, sys, time
from pathlib import Path
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import a11y  # noqa: E402
import color_filter  # noqa: E402

UDID, APP = os.environ["UDID"], os.environ.get("APP_ID", "")


def run(*a, check=False, timeout=60):
    return subprocess.run(list(a), capture_output=True, text=True, timeout=timeout, check=check).stdout


def walk(n, acc):
    if isinstance(n, list):
        for c in n:
            walk(c, acc)
        return
    if not isinstance(n, dict):
        return
    f, label = n.get("frame") or {}, (n.get("AXLabel") or n.get("title") or "").strip()
    value, kind = str(n.get("AXValue") or "").strip(), (n.get("type") or n.get("role_description") or "").strip()
    if f and (label or value or "Field" in kind or kind in ("Button", "TextArea")):
        acc.append((kind, label, value, f))
    walk(n.get("children") or [], acc)


def point_size(root, pixels, memo):
    """Use the full AX frame even if the PNG has been resampled by a fractional factor."""
    frame = root["frame"]
    width, height = round(frame["width"]), round(frame["height"])
    # The same scale must fit both axes, allowing half a pixel of rounding on each.
    error = abs(pixels[0] * height - pixels[1] * width)
    if (min(width, height) >= 300 and not frame.get("x") and not frame.get("y")
            and error <= (width + height) / 2):
        memo.write_text(json.dumps([*pixels, width, height]))
        return width, height
    # A system alert can have a smaller root frame. Reuse only this session's
    # last verified dimensions, and only for an unchanged display.
    kind = root.get("type") or root.get("role_description")
    if kind in ("Alert", "Sheet", "Dialog") and memo.exists():
        px, py, wpt, hpt = json.loads(memo.read_text())
        if pixels == (px, py) and 0 < width <= wpt and 0 < height <= hpt:
            return wpt, hpt
    raise ValueError("missing simulator point dimensions")


out, nn = Path(sys.argv[1]), sys.argv[2]
strict = "--json" in sys.argv[3:]
out.mkdir(parents=True, exist_ok=True)
temp = Path(os.environ.get("RUNNER_TEMP", "/tmp"))
raw = (temp if strict else out) / f"{nn}-raw.png"
run("xcrun", "simctl", "io", UDID, "screenshot", "--type=png", str(raw), check=strict)
try:
    tree = json.loads(run("axe", "describe-ui", "--udid", UDID, check=strict))
except json.JSONDecodeError:
    tree = []
root = tree[0] if isinstance(tree, list) and tree else tree
if strict and not (isinstance(root, dict) and root.get("frame")):
    raise ValueError("missing screen tree")
els: list[tuple[str, str, str, dict]] = []
walk(tree, els)
img = color_filter.apply(Image.open(raw).convert("RGB"))
if strict:
    wpt, hpt = point_size(root, img.size, temp / "display.json")
else:
    memo = temp / "width_points"
    wpt = int((root.get("frame") or {}).get("width", 0)) if isinstance(root, dict) else 0
    if wpt >= 300 and img.size[0] % wpt == 0:
        memo.write_text(str(wpt))           # app in front: trust its frame
    elif memo.exists():
        wpt = int(memo.read_text())         # system alert / home screen: reuse
    else:
        wpt = img.size[0] // 3
    hpt = img.size[1] / (img.size[0] / wpt)
img.resize((wpt, round(hpt))).save(out / f"{nn}.png")
raw.unlink()
lines = []
if not strict:
    print(f"screenshot: {out}/{nn}.png ({wpt}x{round(hpt)} points; positions on the image = positions to tap)")
seen = set()
for kind, label, value, f in els:
    if kind in ("Application", "Window", "ScrollBar") or f.get("width", 0) <= 0:
        continue
    cx, cy = round(f["x"] + f["width"] / 2), round(f["y"] + f["height"] / 2)
    if not (0 <= cx < wpt and 0 <= cy < hpt) or (label, value, cx, cy) in seen:
        continue
    seen.add((label, value, cx, cy))
    name = "field" if "Field" in kind or kind == "TextArea" else ("button" if kind in ("Button", "Link", "Switch", "Cell", "Tab") else "text")
    extra = f" value \"{value[:40]}\"" if value and value != label else ""
    lines.append(f"- {name} \"{(label or value)[:70]}\"{extra} centre=({cx},{cy})")
try:
    check = a11y.ios(tree, wpt, hpt)
    if check:
        lines.append(check)
except Exception:  # the check must never break seeing the screen
    pass
if APP:
    # This optional hint must not discard a fresh PNG and accessibility tree.
    try:
        processes = run("xcrun", "simctl", "spawn", UDID, "launchctl", "list", check=True, timeout=3)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        processes = ""
    if not processes.strip():
        lines.append("WARNING: app status unavailable. Check the screenshot before acting.")
    elif APP not in processes:
        lines.append("WARNING: the app is no longer running (crash or closed).")
if strict:
    print(json.dumps(dict(width=wpt, height=round(hpt), elements="\n".join(lines))))
    sys.exit()
for line in lines:
    print(line)
reports = Path.home() / "Library/Logs/DiagnosticReports"
for p in (reports.glob("*.ips") if reports.exists() else []):
    if time.time() - p.stat().st_mtime < 120:
        print(f"CRASH REPORT: {p.name} (less than 2 min ago)")
