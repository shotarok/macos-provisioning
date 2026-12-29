"""Compare the macOS settings in vars/osx.yml with this Mac. Never changes a setting."""

from __future__ import annotations

import json
import math
import plistlib
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import yaml

GLOBAL: Final[str] = "NSGlobalDomain"
HOTKEYS: Final[str] = "com.apple.symbolichotkeys"
DEFAULTS_LIST: Final[str] = "common_osx_defaults"
HOTKEYS_LIST: Final[str] = "common_osx_hotkeys"
RESTARTS: Final[dict[str, str]] = {
    "com.apple.dock": "Dock",
    "com.apple.finder": "Finder",
}
TAGS: Final[dict[str, str]] = {"com.apple.dock": "dock", "com.apple.finder": "finder"}

# Well-known keys and the value a fresh Mac behaves with (None: not stored).
MOUSE: Final[dict[str, object]] = {
    "MouseButtonMode": "OneButton",
    "MouseOneFingerDoubleTapGesture": 0,
    "MouseTwoFingerDoubleTapGesture": 3,
    "MouseTwoFingerHorizSwipeGesture": 2,
}
TRACKPAD: Final[dict[str, object]] = {
    "Clicking": 0,
    "Dragging": 0,
    "TrackpadCornerSecondaryClick": 0,
    "TrackpadRightClick": 1,
    "TrackpadThreeFingerDrag": 0,
    "TrackpadThreeFingerTapGesture": 2,
}
WATCH: Final[dict[str, dict[str, dict[str, object]]]] = {
    "mouse": {
        GLOBAL: {
            "com.apple.mouse.scaling": None,
            "com.apple.mouse.doubleClickThreshold": None,
            "com.apple.scrollwheel.scaling": None,
            "com.apple.swipescrolldirection": True,
            "com.apple.trackpad.forceClick": True,
            "com.apple.trackpad.scaling": None,
            "com.apple.trackpad.scrolling": None,
            "AppleEnableMouseSwipeNavigateWithScrolls": None,
            "AppleEnableSwipeNavigateWithScrolls": True,
        },
        "com.apple.AppleMultitouchMouse": MOUSE,
        "com.apple.driver.AppleBluetoothMultitouch.mouse": MOUSE,
        "com.apple.AppleMultitouchTrackpad": TRACKPAD,
        "com.apple.driver.AppleBluetoothMultitouch.trackpad": TRACKPAD,
    },
    "keyrepeat": {
        GLOBAL: {
            "ApplePressAndHoldEnabled": True,
            "InitialKeyRepeat": None,
            "KeyRepeat": None,
        },
    },
    "system": {
        GLOBAL: {
            "AppleInterfaceStyle": None,
            "AppleInterfaceStyleSwitchesAutomatically": None,
            "AppleKeyboardUIMode": None,
            "AppleShowScrollBars": None,
            "AppleSpacesSwitchOnActivate": True,
            "NSAutomaticCapitalizationEnabled": True,
            "NSAutomaticDashSubstitutionEnabled": True,
            "NSAutomaticPeriodSubstitutionEnabled": True,
            "NSAutomaticQuoteSubstitutionEnabled": True,
            "NSAutomaticSpellingCorrectionEnabled": True,
            "_HIHideMenuBar": False,
            "com.apple.keyboard.fnState": False,
            "com.apple.sound.beep.volume": None,
        },
        "com.apple.WindowManager": {
            "EnableStandardClickToShowDesktop": True,
            "EnableTiledWindowMargins": True,
            "GloballyEnabled": False,
            "HideDesktop": None,
            "StandardHideDesktopIcons": False,
        },
        "com.apple.menuextra.clock": {
            "ShowAMPM": True,
            "ShowDate": 0,
            "ShowDayOfWeek": True,
            "ShowSeconds": False,
        },
        "com.apple.screencapture": {
            "disable-shadow": False,
            "include-date": True,
            "show-thumbnail": True,
            "target": "file",
            "type": "png",
        },
        "com.apple.spaces": {"spans-displays": False},
    },
    "dock": {
        "com.apple.dock": {
            "autohide": False,
            "autohide-delay": None,
            "autohide-time-modifier": None,
            "expose-group-apps": None,
            "largesize": None,
            "launchanim": True,
            "magnification": False,
            "mineffect": "genie",
            "minimize-to-application": False,
            "mru-spaces": True,
            "orientation": "bottom",
            "show-process-indicators": True,
            "show-recents": True,
            "tilesize": None,
            "wvous-bl-corner": None,
            "wvous-br-corner": None,
            "wvous-tl-corner": None,
            "wvous-tr-corner": None,
        },
    },
    "finder": {
        GLOBAL: {"AppleShowAllExtensions": False},
        "com.apple.finder": {
            "AppleShowAllFiles": False,
            "FXDefaultSearchScope": None,
            "FXEnableExtensionChangeWarning": True,
            "FXPreferredGroupBy": None,
            "FXPreferredViewStyle": None,
            "FXRemoveOldTrashItems": False,
            "NewWindowTarget": None,
            "ShowExternalHardDrivesOnDesktop": True,
            "ShowHardDrivesOnDesktop": False,
            "ShowMountedServersOnDesktop": None,
            "ShowPathbar": False,
            "ShowRemovableMediaOnDesktop": True,
            "ShowStatusBar": False,
            "_FXShowPosixPathInTitle": False,
            "_FXSortFoldersFirst": False,
        },
    },
}
# What the shortcut numbers do.
SHORTCUTS: Final[dict[int, str]] = {
    27: "next window",
    28: "screenshot to file",
    30: "screenshot of an area",
    32: "Mission Control",
    33: "app windows",
    60: "previous input source",
    61: "next input source",
    64: "Spotlight search",
    65: "Spotlight window",
    79: "space to the left",
    81: "space to the right",
    164: "dictation",
}
# The keys a fresh Mac stores, switched off.
FRESH_HOTKEYS: Final[dict[int, list[int]]] = {
    60: [32, 49, 262144],
    61: [32, 49, 786432],
}

# A string that could be a path, address or sentence is never printed or written.
PLAIN_TEXT: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9 _-]{0,32}")

Export = Callable[[str, str | None], dict | None]


@dataclass(frozen=True)
class Change:
    """One stored value: `before` is the list's or a fresh Mac's, `after` this Mac's."""

    kind: str
    domain: str
    key: str
    host: str | None
    before: object
    after: object
    tag: str

    @property
    def note(self) -> str:
        return f"{shown(self.before)} -> {shown(self.after)}"


def defaults(*args: str, host: str | None) -> bytes:
    prefix = ["-currentHost"] if host else []
    command = ["/usr/bin/defaults", *prefix, *args]
    return subprocess.run(command, capture_output=True, check=True, timeout=5).stdout


def run_export(domain: str, host: str | None) -> dict | None:
    """Read a whole domain; None if it cannot be read."""
    try:
        return plistlib.loads(defaults("export", domain, "-", host=host))
    except subprocess.SubprocessError, plistlib.InvalidFileException, ValueError:
        return None


def is_private(value: object) -> bool:
    if isinstance(value, bool | int | float):
        return False
    return not (isinstance(value, str) and PLAIN_TEXT.fullmatch(value))


def shown(value: object) -> str:
    if value is None:
        return "unset"
    if isinstance(value, dict):
        state = "on" if value["enabled"] else "off"
        return f"{state} {value['parameters']}"
    if is_private(value):
        return "(hidden)"
    if isinstance(value, bool):
        return str(value).lower()
    return f"{value:.7g}" if isinstance(value, float) else str(value)


def same(listed: object, here: object) -> bool:
    if isinstance(listed, int | float) and isinstance(here, int | float):
        # `defaults` keeps floats in single precision.
        return math.isclose(listed, here, rel_tol=1e-6)
    return listed == here


def read_settings(path: Path) -> tuple[list[dict], list[dict]]:
    data = yaml.safe_load(path.read_text())
    return data[DEFAULTS_LIST], data[HOTKEYS_LIST]


def hotkey_of(entry: dict | None) -> dict | None:
    """The part of a stored shortcut that the list holds."""
    value = (entry or {}).get("value", {})
    if "parameters" not in value or value.get("type") != "standard":
        return None
    return {"enabled": bool(entry["enabled"]), "parameters": value["parameters"]}


def stored_hotkeys(export: Export) -> dict[int, dict]:
    data = (export(HOTKEYS, None) or {}).get("AppleSymbolicHotKeys", {})
    return {int(n): entry for n, raw in data.items() if (entry := hotkey_of(raw))}


def differing(*, path: Path, export: Export) -> list[Change]:
    """Managed settings whose value on this Mac is not the list's."""
    entries, hotkeys = read_settings(path)
    changes = []
    for entry in entries:
        host = entry.get("host")
        here = (export(entry["domain"], host) or {}).get(entry["key"])
        if not same(entry["value"], here):
            changes.append(
                Change(
                    "setting",
                    entry["domain"],
                    entry["key"],
                    host,
                    entry["value"],
                    here,
                    entry["tag"],
                )
            )
    stored = stored_hotkeys(export)
    for entry in hotkeys:
        listed = {"enabled": entry["enabled"], "parameters": entry["parameters"]}
        if (here := stored.get(entry["id"])) != listed:
            number = str(entry["id"])
            changes.append(
                Change("hotkey", HOTKEYS, number, None, listed, here, "hotkeys")
            )
    return changes


def unmanaged(*, path: Path, export: Export) -> list[Change]:
    """Watched settings that are stored here, not as on a fresh Mac, and not listed."""
    entries, hotkeys = read_settings(path)
    managed = {(e["domain"], e["key"]) for e in entries if not e.get("host")}
    changes = []
    for tag, domains in WATCH.items():
        for domain, keys in domains.items():
            stored = export(domain, None) or {}
            changes += [
                Change("setting", domain, key, None, fresh, stored[key], tag)
                for key, fresh in keys.items()
                if key in stored
                and (domain, key) not in managed
                and not same(fresh, stored[key])
            ]
    listed = {entry["id"] for entry in hotkeys}
    for number, here in sorted(stored_hotkeys(export).items()):
        fresh = FRESH_HOTKEYS.get(number)
        if number in listed or here == {"enabled": False, "parameters": fresh}:
            continue
        before = {"enabled": False, "parameters": fresh} if fresh else None
        changes.append(
            Change("hotkey", HOTKEYS, str(number), None, before, here, "hotkeys")
        )
    return changes


def scalar(value: object) -> str:
    """Write a value as YAML."""
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.7g}"
    plain = re.fullmatch(r"[A-Za-z][A-Za-z0-9 ]*(?<! )", value)
    return value if plain and yaml.safe_load(value) == value else json.dumps(value)


def type_of(*, value: object, listed: str | None) -> tuple[str, object]:
    """The `defaults` type to write, keeping the listed one when the value fits."""
    if listed == "bool" and value in (0, 1):
        return "bool", bool(value)
    if listed == "int" and isinstance(value, float) and value.is_integer():
        return "int", int(value)
    if listed == "float" and isinstance(value, int | float):
        return "float", float(value)
    names = {bool: "bool", int: "int", float: "float", str: "string"}
    return names[type(value)], value


def addable(change: Change) -> bool:
    if change.after is None:
        return False
    return change.kind == "hotkey" or not is_private(change.after)


def entry_line(change: Change) -> str:
    kind, value = type_of(value=change.after, listed=None)
    fields = [f"tag: {change.tag}"]
    if change.host:
        fields.append(f"host: {change.host}")
    fields += [f"domain: {change.domain}", f"key: {change.key}"]
    fields += [f"type: {kind}", f"value: {scalar(value)}"]
    if change.domain in RESTARTS:
        fields.append(f"restart: {RESTARTS[change.domain]}")
    return f"  - {{{', '.join(fields)}}}\n"


def hotkey_line(change: Change) -> str:
    enabled = scalar(change.after["enabled"])
    parameters = change.after["parameters"]
    name = SHORTCUTS.get(int(change.key))
    comment = f"  # {name}" if name else ""
    entry = f"id: {change.key}, enabled: {enabled}, parameters: {parameters}"
    return f"  - {{{entry}}}{comment}\n"


def parse_line(line: str) -> dict:
    return yaml.safe_load(line)[0] if line.startswith("  - {") else {}


def is_line_of(*, entry: dict, change: Change) -> bool:
    if change.kind == "hotkey":
        return entry.get("id") == int(change.key)
    place = (entry.get("domain"), entry.get("key"), entry.get("host"))
    return place == (change.domain, change.key, change.host)


def replaced(*, line: str, change: Change) -> str:
    """The line with this Mac's value; its comment stays."""
    if change.kind == "hotkey":
        comment = line[line.index("}") + 1 :]
        return hotkey_line(change).split("}")[0] + "}" + comment
    listed = parse_line(line)["type"]
    kind, value = type_of(value=change.after, listed=listed)
    line = line.replace(f", type: {listed},", f", type: {kind},", 1)
    pattern = r'(?<=, value: )("(?:[^"\\]|\\.)*"|[^,}]*)'
    return re.sub(pattern, lambda _: scalar(value), line, count=1)


def with_change(*, lines: list[str], change: Change) -> list[str]:
    for index, line in enumerate(lines):
        if is_line_of(entry=parse_line(line), change=change):
            return [
                *lines[:index],
                replaced(line=line, change=change),
                *lines[index + 1 :],
            ]
    name = HOTKEYS_LIST if change.kind == "hotkey" else DEFAULTS_LIST
    start = lines.index(f"{name}:\n") + 1
    end = next(
        (i for i in range(start, len(lines)) if re.match(r"\w", lines[i])), len(lines)
    )
    entries = [(i, parse_line(lines[i])) for i in range(start, end)]
    # After the last entry of the same tag, else after the last entry.
    same_tag = [i for i, entry in entries if entry.get("tag") == change.tag]
    last = max(same_tag or [i for i, entry in entries if entry], default=start - 1)
    new = hotkey_line(change) if change.kind == "hotkey" else entry_line(change)
    return [*lines[: last + 1], new, *lines[last + 1 :]]


def write(*, path: Path, changes: list[Change]) -> None:
    """Put this Mac's values into the list. Raises ValueError and writes nothing."""
    if refused := [c.key for c in changes if not addable(c)]:
        raise ValueError(f"unset or private here, edit by hand: {', '.join(refused)}")
    lines = path.read_text().splitlines(keepends=True)
    for change in changes:
        lines = with_change(lines=lines, change=change)
    path.write_text("".join(lines))
