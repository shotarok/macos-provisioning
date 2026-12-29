#!/usr/bin/env python3
"""Compare the playbook's packages and macOS settings with this Mac.

Never installs anything or changes a setting.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import plistlib
import re
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Final
from xml.parsers.expat import ExpatError

import osx_record
import osx_settings
from osx_settings import Change, Export

LIST_KEYS: Final[dict[str, str]] = {
    "formula": "common_homebrew_packages",
    "cask": "common_homebrew_cask_packages",
}
OPTIONAL_KEY: Final[str] = "common_homebrew_optional_packages"
OFFICIAL_TAPS: Final[frozenset[str]] = frozenset({"homebrew/core", "homebrew/cask"})
NOT_FOUND_ERRORS: Final[tuple[str, ...]] = ("No available", "is unavailable")
ITEM: Final[re.Pattern[str]] = re.compile(r"  - ([\w@.+/-]+)\s*(?:#.*)?")
REPO: Final[Path] = Path(__file__).resolve().parent.parent
VARS_FILE: Final[Path] = REPO / "roles/common/vars/main.yml"
SETTINGS_FILE: Final[Path] = REPO / "roles/common/vars/osx.yml"
# Outside this repository. The dotfiles may carry the first two to the other Mac.
CONFIG_DIR: Final[Path] = Path.home() / ".config/macos-provisioning"
IGNORE_FILE: Final[Path] = CONFIG_DIR / "ignore"
PRIVATE_FILE: Final[Path] = CONFIG_DIR / "Brewfile.private"
LOCAL_IGNORE_FILE: Final[Path] = CONFIG_DIR / "ignore.local"
BREWFILE_WORDS: Final[dict[str, str]] = {"formula": "brew", "cask": "cask"}
BREWFILE_ENTRY: Final[re.Pattern[str]] = re.compile(
    r"""\s*(brew|cask)\s+["']([\w@.+/-]+)["']"""
)
APPS_DIR: Final[Path] = Path("/Applications")
# The list Homebrew itself installs from; `brew info` cannot dump every cask.
CASK_API: Final[str] = "https://formulae.brew.sh/api/cask.json"

Brew = Callable[..., str]
Casks = Callable[[], list[dict]]
Receipt = Callable[[Path], str | None]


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
    apps: list[Finding]
    app_store: list[Finding]
    differs: list[Finding]
    unmanaged: list[Finding]
    ignored: int


@dataclass(frozen=True)
class App:
    path: Path
    name: str
    bundle_id: str
    from_app_store: bool


@dataclass(frozen=True)
class Claim:
    """The apps a cask says it installs or removes."""

    files: frozenset[str]
    bundle_ids: frozenset[str]
    package_ids: frozenset[str]


def run_brew(*args: str) -> str:
    env = {**os.environ, "HOMEBREW_NO_AUTO_UPDATE": "1"}
    return subprocess.run(
        ["brew", *args], capture_output=True, text=True, check=True, env=env
    ).stdout


def fetch_casks() -> list[dict]:
    request = urllib.request.Request(CASK_API, headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=120) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def run_pkgutil(path: Path) -> str | None:
    """Name the installer package that put `path` there, if one did."""
    output = subprocess.run(
        ["pkgutil", "--file-info", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    found = re.search(r"^pkgid: (.+)$", output, re.MULTILINE)
    return found[1] if found else None


def as_list(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else value


def claim_of(cask: dict) -> Claim:
    files: set[str] = set()
    bundle_ids: set[str] = set()
    package_ids: set[str] = set()
    for artifact in cask.get("artifacts") or []:
        if "app" in artifact:
            source, *options = artifact["app"]
            targets = [o["target"] for o in options if "target" in o]
            files.add(Path(artifact.get("target") or [*targets, source][0]).name)
        for stanza in artifact.get("uninstall", []):
            bundle_ids |= set(as_list(stanza.get("quit")))
            package_ids |= set(as_list(stanza.get("pkgutil")))
            files |= {
                Path(path).name
                for path in as_list(stanza.get("delete"))
                if path.startswith("/Applications/") and path.endswith(".app")
            }
    return Claim(frozenset(files), frozenset(bundle_ids), frozenset(package_ids))


def bundle_id_of(info: Path) -> str:
    try:
        with info.open("rb") as file:
            return plistlib.load(file).get("CFBundleIdentifier", "")
    except plistlib.InvalidFileException, ExpatError, ValueError:
        # Some apps ship a plist only Apple's parsers accept.
        return ""


def read_apps(directory: Path) -> list[App]:
    """List apps that did not come with macOS or from Apple."""
    apps = []
    for path in [*directory.glob("*.app"), *directory.glob("*/*.app")]:
        if path.name.startswith("."):
            continue
        # iPhone and iPad apps have no Contents and only come from the App Store.
        if (path / "Wrapper").is_dir():
            apps.append(App(path, path.name, "", True))
            continue
        info = path / "Contents/Info.plist"
        if not info.is_file():
            continue
        bundle_id = bundle_id_of(info)
        if bundle_id.startswith("com.apple."):
            continue
        store_receipt = path / "Contents/_MASReceipt/receipt"
        apps.append(App(path, path.name, bundle_id, store_receipt.is_file()))
    return apps


def casks_for(*, app: App, casks: list[dict]) -> list[dict]:
    """Casks that name this app file; `name@channel` variants only if alone."""
    matches = [c for c in casks if app.name in claim_of(c).files]
    return [c for c in matches if "@" not in c["token"]] or matches


def describe_cask(*, cask: dict, listed: list[str], private: list[str]) -> str:
    if cask.get("disabled"):
        return f"{cask['token']} (disabled)"
    if cask["token"] in private:
        return f"{cask['token']} (private list)"
    if cask["token"] in listed:
        return f"{cask['token']} (listed)"
    return cask["token"]


def from_homebrew(*, app: App, claims: list[Claim], receipt: Receipt) -> bool:
    if any(app.name in c.files or app.bundle_id in c.bundle_ids for c in claims):
        return True
    patterns = [pattern for claim in claims for pattern in claim.package_ids]
    package_id = receipt(app.path) if patterns else None
    return package_id is not None and any(
        re.fullmatch(pattern, package_id) for pattern in patterns
    )


def compare_apps(
    *,
    apps: list[App],
    installed: list[dict],
    linked: set[str],
    casks: Casks,
    receipt: Receipt,
    listed: list[str],
    private: list[str],
) -> tuple[list[Finding], dict[str, str]]:
    """Apps Homebrew did not install, and the listed casks they stand in for."""
    claims = [claim_of(cask) for cask in installed]
    by_hand = [
        app
        for app in apps
        if not app.from_app_store
        and app.name not in linked
        and not from_homebrew(app=app, claims=claims, receipt=receipt)
    ]
    if not by_hand:
        return [], {}
    catalog = casks()
    findings, stand_ins = [], {}
    for app in by_hand:
        matches = casks_for(app=app, casks=catalog)
        names = ", ".join(
            describe_cask(cask=c, listed=listed, private=private) for c in matches
        )
        note = f"cask {names}" if names else None
        findings.append(Finding("app", app.name, note, "ok"))
        stand_ins |= {
            c["token"]: app.name for c in matches if c["token"] in [*listed, *private]
        }
    return findings, stand_ins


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


def parse_packages(data: dict) -> list[Package]:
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
        output = brew("info", "--json=v2", f"--{kind}", *names)
        packages = parse_packages(json.loads(output))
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


def parse_lists(text: str) -> dict[str, list[str]]:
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
    return lists


def read_lists(text: str) -> dict[str, list[str]]:
    lists = parse_lists(text)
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


def read_private(path: Path) -> dict[str, list[str]]:
    """The formulae and casks of the private Brewfile, if there is one."""
    text = path.read_text() if path.exists() else ""
    entries = [m for line in text.splitlines() if (m := BREWFILE_ENTRY.match(line))]
    return {
        kind: [m[2] for m in entries if m[1] == word]
        for kind, word in BREWFILE_WORDS.items()
    }


def private_line(finding: Finding) -> str:
    # A third-party name installs only once trusted; listing it is that decision.
    trusted = ", trusted: true" if "/" in finding.name else ""
    return f'{BREWFILE_WORDS[finding.kind]} "{finding.name}"{trusted}\n'


def mark_private(*, findings: list[Finding], private: dict) -> list[Finding]:
    return [
        replace(f, note=f"private list, {f.note}" if f.note else "private list")
        if f.name in private.get(f.kind, [])
        else f
        for f in findings
    ]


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


def setting_findings(changes: list[Change]) -> list[Finding]:
    """One finding per key, however many domains hold it."""
    notes: dict[tuple[str, str], dict[str, None]] = {}
    for change in changes:
        note = change.note
        if change.kind == "hotkey" and (
            label := osx_settings.SHORTCUTS.get(int(change.key))
        ):
            note = f"{label}, {note}"
        notes.setdefault((change.kind, change.key), {})[note] = None
    return [
        Finding(kind, name, "; ".join(found), "ok")
        for (kind, name), found in notes.items()
    ]


def compare(
    *,
    differs: list[Change],
    unmanaged: list[Change],
    brew: Brew,
    casks: Casks,
    receipt: Receipt,
    vars_file: Path,
    private_file: Path,
    ignore_files: list[Path],
    apps_dir: Path | None,
) -> Report:
    """Compare the lists with this Mac; `apps_dir=None` skips the apps."""
    text = vars_file.read_text()
    listed = read_lists(text)
    # Optional packages may be installed or not.
    optional = parse_lists(text).get(OPTIONAL_KEY, [])
    private = read_private(private_file)
    ignored = set().union(*map(read_ignored, ignore_files))
    data = json.loads(brew("info", "--json=v2", "--installed"))
    installed = parse_packages(data)
    # A plain `brew info --installed` also reports dependencies.
    requested = set(brew("leaves", "--installed-on-request").split())

    unlisted, missing, stale = [], [], []
    for kind, public in listed.items():
        names = [*public, *private[kind]]
        have = [p for p in installed if p.kind == kind]
        unlisted += [
            Finding(kind, p.name, describe(p), status_of(p))
            for p in have
            if (kind == "cask" or p.name in requested)
            and not any(p.is_called(name) for name in [*names, *optional])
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

    apps = read_apps(apps_dir) if apps_dir else []
    by_hand, stand_ins = compare_apps(
        apps=apps,
        installed=data.get("casks", []),
        # Homebrew's own links, since a cask may rename its app after installing.
        linked={p.name for p in Path(brew("--caskroom").strip()).glob("*/*/*.app")},
        casks=casks,
        receipt=receipt,
        listed=listed["cask"],
        private=private["cask"],
    )
    missing = [
        replace(f, note=f"{stand_ins[f.name]} is there, not from Homebrew")
        if f.kind == "cask" and f.name in stand_ins
        else f
        for f in missing
    ]
    missing = mark_private(findings=missing, private=private)
    stale = mark_private(findings=stale, private=private)
    store = [Finding("app", a.name, None, "ok") for a in apps if a.from_app_store]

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
    settings = [setting_findings(differs), setting_findings(unmanaged)]
    kept = [
        kept_unlisted,
        kept_missing,
        kept_stale,
        keep(by_hand),
        keep(store),
        *map(keep, settings),
    ]
    found = [unlisted, missing, stale, by_hand, store, *settings]
    return Report(*kept, ignored=sum(map(len, found)) - sum(map(len, kept)))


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
    if report.apps:
        lines.append(
            f"Apps not from Homebrew, the App Store or Apple ({len(report.apps)})"
        )
        lines += [f"  {f.name}: {f.note}" for f in report.apps if f.note]
        if plain := [f.name for f in report.apps if not f.note]:
            lines.append(f"  no cask: {', '.join(plain)}")
    if report.app_store:
        lines.append(f"App Store apps ({len(report.app_store)})")
        lines.append(f"  {', '.join(f.name for f in report.app_store)}")
    for title, findings in (
        ("Settings that differ, list -> this Mac", report.differs),
        ("Settings changed here, not listed, fresh Mac -> this Mac", report.unmanaged),
    ):
        if findings:
            lines.append(f"{title} ({len(findings)})")
            lines += [
                f"  {'hotkey:' if f.kind == 'hotkey' else ''}{f.name}: {f.note}"
                for f in findings
            ]
    if not lines:
        lines.append("Nothing to do.")
    if report.ignored:
        lines.append(f"Ignored: {report.ignored}")
    return "\n".join(lines)


def problems(report: Report) -> list[Finding]:
    """What a finished playbook run must not leave behind."""
    stale = [f for f in report.stale if f.status != "deprecated"]
    return [*report.missing, *stale, *report.differs]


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
        choices = " or ".join(f"{found}:{name}" for found, _ in matches)
        raise ValueError(f"{value} is ambiguous: use {choices}")
    return next(iter(matches.values()))


def casks_of_apps(apps: list[Finding]) -> list[Finding]:
    """The casks, not yet listed, that could take over a hand-installed app."""
    findings = []
    for app in apps:
        for entry in app.note.removeprefix("cask ").split(", ") if app.note else []:
            token, _, mark = entry.partition(" ")
            if mark not in ("(listed)", "(private list)"):
                status = "disabled" if mark == "(disabled)" else "ok"
                findings.append(Finding("cask", token, None, status))
    return findings


def add(
    *,
    values: list[str],
    report: Report,
    changes: list[Change],
    vars_file: Path,
    settings_file: Path,
) -> list[Finding]:
    addable = [
        *report.unlisted,
        *casks_of_apps(report.apps),
        *report.differs,
        *report.unmanaged,
    ]
    chosen = [pick(value=value, findings=addable) for value in values]
    if broken := [f.name for f in chosen if f.status in ("gone", "disabled")]:
        raise ValueError(f"Homebrew cannot install: {', '.join(broken)}")
    names = {(f.kind, f.name) for f in chosen}
    if wanted := [c for c in changes if (c.kind, c.key) in names]:
        osx_settings.write(path=settings_file, changes=wanted)
    text = vars_file.read_text()
    for finding in chosen:
        if finding.kind in LIST_KEYS:
            text = insert_sorted(text=text, kind=finding.kind, name=finding.name)
    vars_file.write_text(text)
    return chosen


def add_private(
    *, values: list[str], report: Report, private_file: Path
) -> list[Finding]:
    addable = [*report.unlisted, *casks_of_apps(report.apps)]
    chosen = [pick(value=value, findings=addable) for value in values]
    if broken := [f.name for f in chosen if f.status in ("gone", "disabled")]:
        raise ValueError(f"Homebrew cannot install: {', '.join(broken)}")
    text = private_file.read_text() if private_file.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    private_file.parent.mkdir(parents=True, exist_ok=True)
    private_file.write_text(text + "".join(map(private_line, chosen)))
    return chosen


def ignore(*, values: list[str], report: Report, ignore_file: Path) -> list[Finding]:
    deprecated = [f for f in report.stale if f.status == "deprecated"]
    findings = [
        *report.unlisted,
        *report.missing,
        *deprecated,
        *report.apps,
        *report.app_store,
        *report.differs,
        *report.unmanaged,
    ]
    chosen = [pick(value=value, findings=findings) for value in values]
    ignore_file.parent.mkdir(parents=True, exist_ok=True)
    with ignore_file.open("a") as file:
        file.writelines(f"{f.kind}:{f.name}\n" for f in chosen)
    return chosen


def main(
    argv: Sequence[str],
    *,
    brew: Brew,
    casks: Casks,
    receipt: Receipt,
    export: Export,
    domains: osx_record.Domains,
    ask: Callable[[str], str],
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--json", action="store_true", help="print the report as JSON")
    action.add_argument(
        "--check",
        action="store_true",
        help="print the report; fail if this Mac lacks what is listed",
    )
    action.add_argument(
        "--add", nargs="+", metavar="NAME", help="put reported names into the lists"
    )
    action.add_argument(
        "--add-private",
        nargs="+",
        metavar="NAME",
        help="put packages into the private Brewfile, outside this repository",
    )
    action.add_argument(
        "--ignore", nargs="+", metavar="NAME", help="no: stop reporting these names"
    )
    action.add_argument(
        "--only-here",
        nargs="+",
        metavar="NAME",
        help="stop reporting names that only this Mac should have",
    )
    action.add_argument(
        "--record",
        action="store_true",
        help="show what a change in System Settings stores, and offer to add it",
    )
    parser.add_argument("--vars-file", type=Path, default=VARS_FILE)
    parser.add_argument("--settings-file", type=Path, default=SETTINGS_FILE)
    parser.add_argument("--ignore-file", type=Path, default=IGNORE_FILE)
    parser.add_argument("--local-ignore-file", type=Path, default=LOCAL_IGNORE_FILE)
    parser.add_argument("--private-file", type=Path, default=PRIVATE_FILE)
    parser.add_argument("--apps-dir", type=Path, default=APPS_DIR)
    args = parser.parse_args(argv)

    if args.record:
        try:
            osx_record.record(
                export=export, domains=domains, ask=ask, path=args.settings_file
            )
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        return 0

    differs = osx_settings.differing(path=args.settings_file, export=export)
    unmanaged = osx_settings.unmanaged(path=args.settings_file, export=export)
    report = compare(
        differs=differs,
        unmanaged=unmanaged,
        brew=brew,
        casks=casks,
        receipt=receipt,
        vars_file=args.vars_file,
        private_file=args.private_file,
        ignore_files=[args.ignore_file, args.local_ignore_file],
        # `--check` is about the lists only, so it needs no download.
        apps_dir=None if args.check else args.apps_dir,
    )
    try:
        if args.add:
            chosen = add(
                values=args.add,
                report=report,
                changes=[*differs, *unmanaged],
                vars_file=args.vars_file,
                settings_file=args.settings_file,
            )
            for f in chosen:
                print(f"added {f.kind} {f.name}")
        elif args.add_private:
            chosen = add_private(
                values=args.add_private, report=report, private_file=args.private_file
            )
            for f in chosen:
                print(f"added {f.kind} {f.name} to {args.private_file}")
        elif args.ignore or args.only_here:
            chosen = ignore(
                values=args.ignore or args.only_here,
                report=report,
                ignore_file=args.ignore_file if args.ignore else args.local_ignore_file,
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
    sys.exit(
        main(
            sys.argv[1:],
            brew=run_brew,
            casks=fetch_casks,
            receipt=run_pkgutil,
            export=osx_settings.run_export,
            domains=osx_record.run_domains,
            ask=input,
        )
    )
