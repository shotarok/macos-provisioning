import fnmatch
from typing import Final

import pytest

from ci_scope import FULL, PACKAGES, PATH_TAGS, REPO, Scope, choose, git

BEFORE: Final[dict] = {
    "common_homebrew_packages": ["git", "jq"],
    "common_homebrew_cask_packages": ["slack"],
    "common_homebrew_optional_packages": ["tart"],
}


@pytest.mark.parametrize(
    ("paths", "tags"),
    [
        (["README.md", "scripts/drift.py", "docs/drift-loop.md"], ("always",)),
        (["roles/common/vars/osx.yml"], ("always", "osx_defaults")),
        (
            ["roles/gitconfig/files/gitignore", "roles/common/files/.tmux.conf"],
            ("always", "dotfiles", "gitconfig"),
        ),
        (["README.md", "uv.lock"], ("all",)),
        (["roles/common/tasks/homebrew.yml"], ("all",)),
        ([".github/workflows/ansible-playbook.yml"], ("all",)),
        (["something/new.yml"], ("all",)),
        (["scripts/ci_scope.py"], ("all",)),
    ],
)
def test_paths_choose_the_tags(paths: list[str], tags: tuple[str, ...]) -> None:
    assert choose(paths=paths, before=BEFORE, after=BEFORE) == Scope(tags=tags)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"common_homebrew_packages": ["git", "jq", "ripgrep"]},
            Scope(("always", "brew"), {"common_homebrew_packages": ["ripgrep"]}),
        ),
        (
            {"common_homebrew_cask_packages": ["cursor"]},
            Scope(("always", "cask"), {"common_homebrew_cask_packages": ["cursor"]}),
        ),
        ({"common_homebrew_packages": ["git"]}, Scope(("always",))),
        ({"common_homebrew_optional_packages": []}, Scope(("always",))),
        ({"common_something_new": 1}, FULL),
        ({"common_homebrew_packages": None}, FULL),
    ],
)
def test_only_added_packages_are_installed(change: dict, expected: Scope) -> None:
    after = {**BEFORE, **change}

    assert choose(paths=[PACKAGES], before=BEFORE, after=after) == expected


def test_only_the_full_test_uses_both_runners() -> None:
    assert FULL.outputs() == (
        'full=true\ntags=all\nextra_vars={}\nrunners=["macos-latest", "xcode-27"]\n'
    )
    assert Scope(("always",)).outputs() == (
        'full=false\ntags=always\nextra_vars={}\nrunners=["macos-latest"]\n'
    )


def test_every_pattern_matches_a_file() -> None:
    files = git("ls-files").splitlines()

    assert [p for p, _ in PATH_TAGS if not fnmatch.filter(files, p)] == []
    assert (REPO / PACKAGES).is_file()
