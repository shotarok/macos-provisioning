#!/usr/bin/env python3
"""Pick the parts of the playbook that a pull request has to test."""

from __future__ import annotations

import argparse
import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Final

import yaml

REPO: Final[Path] = Path(__file__).resolve().parent.parent
PACKAGES: Final[str] = "roles/common/vars/main.yml"
PACKAGE_TAGS: Final[dict[str, str]] = {
    "common_homebrew_packages": "brew",
    "common_homebrew_cask_packages": "cask",
}
# CI never installs these.
UNTESTED_KEYS: Final[frozenset[str]] = frozenset({"common_homebrew_optional_packages"})

# The first match wins. A path that matches nothing needs the full test.
PATH_TAGS: Final[tuple[tuple[str, str | None], ...]] = (
    ("roles/gitconfig/*", "gitconfig"),
    ("roles/common/files/*", "dotfiles"),
    ("roles/common/tasks/dotfiles.yml", "dotfiles"),
    ("roles/common/tasks/claude-code.yml", "claude"),
    ("roles/common/tasks/homebrew-private.yml", "private"),
    ("roles/common/tasks/osx-*.yml", "osx_defaults"),
    ("roles/common/vars/osx.yml", "osx_defaults"),
    ("roles/common/library/*", "osx_defaults"),
    ("roles/common/handlers/*", "osx_defaults"),
    # Off by default, so the full test skips them too.
    ("roles/common/tasks/power.yml", None),
    ("roles/common/tasks/tart.yml", None),
    # Covered by the lint workflow.
    ("scripts/drift.py", None),
    ("scripts/osx_*.py", None),
    ("tests/*", None),
    ("docs/*", None),
    ("*.md", None),
    ("test-local.sh", None),
    (".gitignore", None),
    (".yamllint.yml", None),
    (".github/dependabot.yml", None),
    (".github/workflows/lint.yml", None),
)


@dataclass(frozen=True)
class Scope:
    """What to pass to ansible-playbook as `--tags` and `--extra-vars`."""

    tags: tuple[str, ...]
    extra_vars: dict[str, list[str]] = field(default_factory=dict)

    @property
    def full(self) -> bool:
        return self.tags == ("all",)

    def outputs(self) -> str:
        """The lines for GITHUB_OUTPUT."""
        # macos-latest always runs, because the repository requires that check.
        runners = ["macos-latest", *(["xcode-27"] if self.full else [])]
        values = {
            "full": json.dumps(self.full),
            "tags": ",".join(self.tags),
            "extra_vars": json.dumps(self.extra_vars),
            "runners": json.dumps(runners),
        }
        return "".join(f"{key}={value}\n" for key, value in values.items())


FULL: Final[Scope] = Scope(tags=("all",))


def added_packages(*, before: dict, after: dict) -> dict[str, list[str]] | None:
    """The new packages of each list, or None if something else changed."""
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    if changed - PACKAGE_TAGS.keys() - UNTESTED_KEYS:
        return None
    # The playbook loops over each list, so one that is gone or null breaks it.
    lists = changed & PACKAGE_TAGS.keys()
    if not all(isinstance(after.get(key), list) for key in lists):
        return None
    added = {
        key: [name for name in after[key] if name not in before.get(key, [])]
        for key in PACKAGE_TAGS
        if key in changed
    }
    return {key: names for key, names in added.items() if names}


def choose(*, paths: Sequence[str], before: dict, after: dict) -> Scope:
    """Fall back to the full test for anything that is not clearly one part."""
    tags = {"always"}
    for path in paths:
        if path == PACKAGES:
            continue
        match = next((t for t in PATH_TAGS if fnmatch(path, t[0])), None)
        if match is None:
            return FULL
        if match[1]:
            tags.add(match[1])

    added = added_packages(before=before, after=after)
    if added is None:
        return FULL
    tags |= {PACKAGE_TAGS[key] for key in added}
    return Scope(tags=tuple(sorted(tags)), extra_vars=added)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout


def packages_at(*, commit: str) -> dict:
    return yaml.safe_load(git("show", f"{commit}:{PACKAGES}"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="the commit to compare HEAD with")
    base = parser.parse_args().base
    # Without renames, a moved file counts under its old path as well.
    paths = git("diff", "--name-only", "--no-renames", base, "HEAD").splitlines()
    scope = choose(
        paths=paths, before=packages_at(commit=base), after=packages_at(commit="HEAD")
    )
    print(scope.outputs(), end="")


if __name__ == "__main__":
    main()
