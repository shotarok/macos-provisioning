#!/usr/bin/env python3
"""Compare the playbook's Homebrew lists with this Mac. Never installs anything."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

LIST_KEYS: Final[dict[str, str]] = {
    "formula": "common_homebrew_packages",
    "cask": "common_homebrew_cask_packages",
}
OFFICIAL_TAPS: Final[frozenset[str]] = frozenset({"homebrew/core", "homebrew/cask"})
NOT_FOUND_ERRORS: Final[tuple[str, ...]] = ("No available", "is unavailable")
ITEM: Final[re.Pattern[str]] = re.compile(r"  - ([\w@.+/-]+)\s*(?:#.*)?")
REPO: Final[Path] = Path(__file__).resolve().parent.parent
VARS_FILE: Final[Path] = REPO / "roles/common/vars/main.yml"
IGNORE_FILE: Final[Path] = Path.home() / ".config/macos-provisioning/ignore"

Brew = Callable[..., str]


@dataclass(frozen=True)
class Package:
    kind: str
    name: str
    other_names: frozenset[str]
    old_names: frozenset[str]
    tap: str | None
    disabled: str | None
    deprecated: str | None

    def is_called(self, name: str) -> bool:
        return name == self.name or name in self.other_names


@dataclass(frozen=True)
class Finding:
    kind: str
    name: str
    note: str | None
    status: str


@dataclass(frozen=True)
class Report:
    unlisted: list[Finding]
    missing: list[Finding]
    stale: list[Finding]
    ignored: int


def run_brew(*args: str) -> str:
    env = {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1"}
    return subprocess.run(
        ["brew", *args], capture_output=True, text=True, check=True, env=env
    ).stdout


def parse_package(*, kind: str, raw: dict) -> Package:
    if kind == "formula":
        name, short_name = raw["full_name"], raw["name"]
        old_names = frozenset(raw.get("oldnames") or [])
        aliases = frozenset(raw.get("aliases") or [])
    else:
        name, short_name = raw["full_token"], raw["token"]
        old_names = frozenset(raw.get("old_tokens") or [])
        aliases = frozenset()
    disabled = deprecated = None
    if raw.get("disabled"):
        disabled = f"disabled {raw['disable_date']} ({raw['disable_reason']})"
    elif raw.get("deprecated"):
        deprecated = (
            f"deprecated {raw['deprecation_date']} ({raw['deprecation_reason']})"
        )
    return Package(
        kind=kind,
        name=name,
        other_names=old_names | aliases | {short_name},
        old_names=old_names,
        tap=raw.get("tap"),
        disabled=disabled,
        deprecated=deprecated,
    )


def brew_info(*, brew: Brew, args: Sequence[str]) -> list[Package]:
    data = json.loads(brew("info", "--json=v2", *args))
    return [
        parse_package(kind=kind, raw=raw)
        for kind, key in (("formula", "formulae"), ("cask", "casks"))
        for raw in data.get(key, [])
    ]


def look_up(*, brew: Brew, kind: str, names: list[str]) -> dict[str, Package | None]:
    """Ask Homebrew about each name; None means it no longer knows the name."""
    if not names:
        return {}
    try:
        packages = brew_info(brew=brew, args=[f"--{kind}", *names])
    except subprocess.CalledProcessError as error:
        # One unknown name fails the whole batch.
        if len(names) > 1:
            found: dict[str, Package | None] = {}
            for name in names:
                found |= look_up(brew=brew, kind=kind, names=[name])
            return found
        if any(message in error.stderr for message in NOT_FOUND_ERRORS):
            return {names[0]: None}
        raise
    return {
        name: next((p for p in packages if p.is_called(name)), None) for name in names
    }


def read_lists(text: str) -> dict[str, list[str]]:
    lists: dict[str, list[str]] = {}
    key = None
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#") or line == "---":
            continue
        if header := re.fullmatch(r"(\w+):", line):
            key = header[1]
            lists[key] = []
        elif key and (item := ITEM.fullmatch(line)):
            lists[key].append(item[1])
        else:
            raise ValueError(f"vars file line {number} is not a list item: {line!r}")
    return {kind: lists[key] for kind, key in LIST_KEYS.items()}


def insert_sorted(*, text: str, kind: str, name: str) -> str:
    lines = text.splitlines(keepends=True)
    position = lines.index(f"{LIST_KEYS[kind]}:\n") + 1
    for index in range(position, len(lines)):
        item = ITEM.fullmatch(lines[index].rstrip("\n"))
        if item and item[1] > name:
            break
        if item:
            position = index + 1
        elif lines[index].strip() and not lines[index].lstrip().startswith("#"):
            break
    return "".join([*lines[:position], f"  - {name}\n", *lines[position:]])


def read_ignored(path: Path) -> set[tuple[str, str]]:
    """Read `kind:name` or bare `name` lines."""
    if not path.exists():
        return set()
    ignored: set[tuple[str, str]] = set()
    for line in path.read_text().splitlines():
        entry = line.split("#", 1)[0].strip()
        if not entry:
            continue
        kind, separator, name = entry.partition(":")
        if separator:
            ignored.add((kind, name))
        else:
            ignored |= {(known, entry) for known in LIST_KEYS}
    return ignored


def describe(package: Package) -> str | None:
    if package.tap is None:
        return "no longer in Homebrew"
    notes = [package.disabled, package.deprecated]
    if package.tap not in OFFICIAL_TAPS:
        notes.append(f"third-party tap {package.tap}")
    return ", ".join(note for note in notes if note) or None


def status_of(package: Package) -> str:
    if package.tap is None:
        return "gone"
    if package.disabled:
        return "disabled"
    if package.deprecated:
        return "deprecated"
    return "ok"


def find_stale(*, kind: str, name: str, package: Package | None) -> Finding | None:
    if package is None:
        return Finding(kind, name, "not found in Homebrew", "gone")
    if name in package.old_names:
        return Finding(kind, name, f"renamed to {package.name}", "renamed")
    if package.disabled:
        return Finding(kind, name, package.disabled, "disabled")
    if package.deprecated:
        return Finding(kind, name, package.deprecated, "deprecated")
    return None


def compare(*, brew: Brew, vars_file: Path, ignore_file: Path) -> Report:
    listed = read_lists(vars_file.read_text())
    ignored = read_ignored(ignore_file)
    installed = brew_info(brew=brew, args=["--installed"])
    # A plain `brew info --installed` also reports dependencies.
    requested = set(brew("leaves", "--installed-on-request").split())

    unlisted, missing, stale = [], [], []
    for kind, names in listed.items():
        have = [p for p in installed if p.kind == kind]
        unlisted += [
            Finding(kind, p.name, describe(p), status_of(p))
            for p in have
            if (kind == "cask" or p.name in requested)
            and not any(p.is_called(name) for name in names)
        ]
        absent = [n for n in names if not any(p.is_called(n) for p in have)]
        missing += [Finding(kind, name, None, "ok") for name in absent]
        # Looking up an untapped third-party name could add the tap.
        known = look_up(brew=brew, kind=kind, names=[n for n in names if "/" not in n])
        stale += [
            finding
            for name, package in known.items()
            if (finding := find_stale(kind=kind, name=name, package=package))
        ]

    def keep(findings: list[Finding]) -> list[Finding]:
        return sorted(
            (f for f in findings if (f.kind, f.name) not in ignored),
            key=lambda f: (f.kind, f.name),
        )

    kept_unlisted, kept_missing = keep(unlisted), keep(missing)
    # Only a deprecation can be ignored: the other problems break the playbook.
    kept_stale = sorted(
        (
            f
            for f in stale
            if f.status != "deprecated" or (f.kind, f.name) not in ignored
        ),
        key=lambda f: (f.kind, f.name),
    )
    hidden = len(unlisted) + len(missing) + len(stale)
    shown = len(kept_unlisted) + len(kept_missing) + len(kept_stale)
    return Report(kept_unlisted, kept_missing, kept_stale, hidden - shown)


def format_report(report: Report) -> str:
    lines = []
    for title, findings in (
        ("Installed by hand, not listed", report.unlisted),
        ("Listed, not installed", report.missing),
        ("Listed, needs a fix", report.stale),
    ):
        if not findings:
            continue
        lines.append(f"{title} ({len(findings)})")
        for kind in LIST_KEYS:
            if plain := [f.name for f in findings if f.kind == kind and not f.note]:
                lines.append(f"  {kind}: {' '.join(plain)}")
        lines += [f"  {f.kind} {f.name}: {f.note}" for f in findings if f.note]
    if not lines:
        lines.append("Nothing to do.")
    if report.ignored:
        lines.append(f"Ignored: {report.ignored}")
    return "\n".join(lines)


def problems(report: Report) -> list[Finding]:
    """What a finished playbook run must not leave behind."""
    return [*report.missing, *(f for f in report.stale if f.status != "deprecated")]


def pick(*, value: str, findings: list[Finding]) -> Finding:
    """Resolve `name` or `kind:name` to exactly one finding."""
    kind, separator, name = value.partition(":")
    if not separator:
        kind, name = "", value
    matches = {
        (f.kind, f.name): f for f in findings if f.name == name and kind in ("", f.kind)
    }
    if not matches:
        raise ValueError(f"{value} is not in the report")
    if len(matches) > 1:
        raise ValueError(f"{value} is ambiguous: use formula:{name} or cask:{name}")
    return next(iter(matches.values()))


def add(*, values: list[str], report: Report, vars_file: Path) -> list[Finding]:
    chosen = [pick(value=value, findings=report.unlisted) for value in values]
    if broken := [f.name for f in chosen if f.status in ("gone", "disabled")]:
        raise ValueError(f"Homebrew cannot install: {', '.join(broken)}")
    text = vars_file.read_text()
    for finding in chosen:
        text = insert_sorted(text=text, kind=finding.kind, name=finding.name)
    vars_file.write_text(text)
    return chosen


def ignore(*, values: list[str], report: Report, ignore_file: Path) -> list[Finding]:
    deprecated = [f for f in report.stale if f.status == "deprecated"]
    findings = [*report.unlisted, *report.missing, *deprecated]
    chosen = [pick(value=value, findings=findings) for value in values]
    ignore_file.parent.mkdir(parents=True, exist_ok=True)
    with ignore_file.open("a") as file:
        file.writelines(f"{f.kind}:{f.name}\n" for f in chosen)
    return chosen


def main(argv: Sequence[str], *, brew: Brew) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--json", action="store_true", help="print the report as JSON")
    action.add_argument(
        "--check",
        action="store_true",
        help="print the report; fail if a listed package is missing or broken",
    )
    action.add_argument(
        "--add", nargs="+", metavar="NAME", help="add unlisted names to the vars file"
    )
    action.add_argument(
        "--ignore", nargs="+", metavar="NAME", help="stop reporting names on this Mac"
    )
    parser.add_argument("--vars-file", type=Path, default=VARS_FILE)
    parser.add_argument("--ignore-file", type=Path, default=IGNORE_FILE)
    args = parser.parse_args(argv)

    report = compare(brew=brew, vars_file=args.vars_file, ignore_file=args.ignore_file)
    try:
        if args.add:
            for f in add(values=args.add, report=report, vars_file=args.vars_file):
                print(f"added {f.kind} {f.name}")
        elif args.ignore:
            chosen = ignore(
                values=args.ignore, report=report, ignore_file=args.ignore_file
            )
            for f in chosen:
                print(f"ignored {f.kind} {f.name}")
        elif args.json:
            print(json.dumps(asdict(report), indent=2))
        else:
            print(format_report(report))
            return 1 if args.check and problems(report) else 0
    except ValueError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], brew=run_brew))
