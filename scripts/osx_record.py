"""Find what a change in System Settings stored. Snapshots stay in memory."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Final

import osx_settings
from osx_settings import GLOBAL, HOTKEYS, Change, Export

# Keys that change by themselves, or hold what was used rather than what was chosen.
NOISE: Final[re.Pattern[str]] = re.compile(
    r"recent|last|dates?$|time$|stamp|uuid|guid|id$|window|frame|bookmark|path|url|count"
    r"|version|cache|NSNav|history|analytics|token|email|user|account|serial|host|phone"
    r"|name$|migrat|loc$|position|region|seen|shown|^did|width|search|heartbeat|checkin"
    r"|usage|launch(es|ed)|session|^FXICloud|^FXSidebar|^Sidebar|^Tags|trash-full"
    r"|HasDisplayed|Upgraded|^FK_|GoTo|^NSToolbar|^NSSplit|^NSStatusItem",
    re.I,
)
# Settings that a name above would hide.
KEPT: Final[frozenset[str]] = frozenset(
    key
    for domains in osx_settings.WATCH.values()
    for keys in domains.values()
    for key in keys
)

# Privacy-protected: macOS does not answer for these, and they hold personal data.
PROTECTED: Final[frozenset[str]] = frozenset(
    {
        "com.apple.AddressBook",
        "com.apple.MobileSMS",
        "com.apple.Music",
        "com.apple.TV",
        "com.apple.homed",
        "com.apple.homed.notbackedup",
        "com.apple.madrid",
        "com.apple.messages.pinning",
        "com.apple.mobilephone",
        "com.apple.systempreferences",
    }
)

Domains = Callable[[str | None], list[str]]
# None: the domain could not be read.
Snapshot = dict[tuple[str, str | None], dict | None]


def run_domains(host: str | None) -> list[str]:
    try:
        output = osx_settings.defaults("domains", host=host).decode()
    except subprocess.CalledProcessError:
        return []
    return [name for name in (part.strip() for part in output.split(",")) if name]


def snapshot(*, export: Export, domains: Domains, skip: set) -> Snapshot:
    taken = {}
    for host in (None, "currentHost"):
        for domain in [GLOBAL, *domains(host)]:
            # A domain named by a path or an address is someone's data.
            if "/" in domain or "@" in domain or domain in PROTECTED:
                continue
            if (domain, host) not in skip:
                taken[domain, host] = export(domain, host)
    return taken


def is_noise(key: str) -> bool:
    if "/" in key or "@" in key:
        return True
    return key not in KEPT and bool(NOISE.search(key))


def is_simple(value: object) -> bool:
    return value is None or isinstance(value, bool | int | float | str)


def tag_of(*, domain: str, key: str) -> str:
    for tag, domains in osx_settings.WATCH.items():
        if key in domains.get(domain, {}):
            return tag
    return osx_settings.TAGS.get(domain, "system")


def compare(*, before: Snapshot, after: Snapshot) -> tuple[list[Change], list[str]]:
    """The changed values, and the names of changed lists and dictionaries."""
    changes, others = [], []
    for domain, host in sorted(before.keys() | after.keys(), key=str):
        old, new = before.get((domain, host), {}), after.get((domain, host), {})
        if old is None or new is None:
            continue
        for key in sorted(old.keys() | new.keys()):
            was, now = old.get(key), new.get(key)
            if osx_settings.same(was, now):
                continue
            if domain == HOTKEYS and key == "AppleSymbolicHotKeys":
                changes += compare_hotkeys(was=was or {}, now=now or {})
            elif is_noise(key):
                continue
            elif is_simple(was) and is_simple(now):
                tag = tag_of(domain=domain, key=key)
                changes.append(Change("setting", domain, key, host, was, now, tag))
            else:
                others.append(f"{domain} {key}")
    return changes, others


def compare_hotkeys(*, was: dict, now: dict) -> list[Change]:
    changes = []
    for number in sorted(was.keys() | now.keys(), key=int):
        old = osx_settings.hotkey_of(was.get(number))
        new = osx_settings.hotkey_of(now.get(number))
        if old != new:
            changes.append(Change("hotkey", HOTKEYS, number, None, old, new, "hotkeys"))
    return changes


def describe(change: Change) -> str:
    if change.kind == "hotkey":
        name = osx_settings.SHORTCUTS.get(int(change.key), "")
        return f"shortcut {change.key} {name}".rstrip() + f": {change.note}"
    host = " (this host)" if change.host else ""
    return f"{change.domain} {change.key}{host}: {change.note}"


def record(
    *, export: Export, domains: Domains, ask: Callable[[str], str], path: Path
) -> None:
    """Compare two snapshots around a change, and add what the owner picks."""
    before = snapshot(export=export, domains=domains, skip=set())
    ask("Change something in System Settings, then press Enter. ")
    # Asking again for a domain that did not answer would only wait again.
    unread = {place for place, data in before.items() if data is None}
    after = snapshot(export=export, domains=domains, skip=unread)
    changes, others = compare(before=before, after=after)
    if not changes and not others:
        print("Nothing changed.")
        return
    for number, change in enumerate(changes, start=1):
        mark = "" if osx_settings.addable(change) else " [cannot be added]"
        print(f"{number}. {describe(change)}{mark}")
    if others:
        print(f"Also changed, not single values: {', '.join(others)}")
    if not any(osx_settings.addable(change) for change in changes):
        return
    try:
        answer = ask("Add which numbers? (Enter: none) ")
    except EOFError:
        return
    numbers = [int(word) for word in answer.replace(",", " ").split()]
    if unknown := [n for n in numbers if not 1 <= n <= len(changes)]:
        raise ValueError(f"no such number: {unknown[0]}")
    chosen = [changes[n - 1] for n in numbers]
    osx_settings.write(path=path, changes=chosen)
    for change in chosen:
        print(f"added {describe(change)}")
