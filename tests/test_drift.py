import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

import drift

VARS: Final[str] = """common_homebrew_packages:
  - ag
  - git
  - vanished

common_homebrew_cask_packages:
  - cursor
  - slack  # chat
"""


def formula(name: str, **extra: object) -> dict:
    return {"name": name, "full_name": name, "tap": "homebrew/core", **extra}


def cask(token: str, **extra: object) -> dict:
    return {"token": token, "full_token": token, "tap": "homebrew/cask", **extra}


class FakeBrew:
    def __init__(self) -> None:
        self.formulae = [
            formula("the_silver_searcher", aliases=["ag"]),
            formula("git"),
            formula("jq"),
            formula("libfoo"),
        ]
        self.casks = [
            cask("grok-build-app", old_tokens=["cursor"]),
            cask("zoom"),
            cask("arc", disabled=True, disable_date="D", disable_reason="R"),
        ]
        self.installed = {"the_silver_searcher", "jq", "libfoo", "zoom", "arc"}
        self.leaves = ["the_silver_searcher", "jq"]

    def __call__(self, *args: str) -> str:
        if args[0] == "leaves":
            return "\n".join(self.leaves)
        everything = {"--formula": self.formulae, "--cask": self.casks}
        if args[2] == "--installed":
            return json.dumps(
                {
                    key: [p for p in packages if p["full_" + field] in self.installed]
                    for key, field, packages in (
                        ("formulae", "name", self.formulae),
                        ("casks", "token", self.casks),
                    )
                }
            )
        flag, names = args[2], args[3:]
        found = []
        for name in names:
            matches = [p for p in everything[flag] if name in self.names_of(p)]
            if not matches:
                raise subprocess.CalledProcessError(
                    1, "brew", stderr=f"Error: No available formula {name}"
                )
            found += matches
        key = "formulae" if flag == "--formula" else "casks"
        return json.dumps({key: found})

    @staticmethod
    def names_of(package: dict) -> list[str]:
        return [
            package.get("name") or package["token"],
            *package.get("aliases", []),
            *package.get("old_tokens", []),
        ]


@pytest.fixture
def brew() -> FakeBrew:
    return FakeBrew()


@pytest.fixture
def vars_file(tmp_path: Path) -> Path:
    path = tmp_path / "main.yml"
    path.write_text(VARS)
    return path


@pytest.fixture
def ignore_file(tmp_path: Path) -> Path:
    return tmp_path / "config" / "ignore"


@pytest.fixture
def run(brew: FakeBrew, vars_file: Path, ignore_file: Path) -> Callable[..., int]:
    def _run(*argv: str) -> int:
        files = ["--vars-file", str(vars_file), "--ignore-file", str(ignore_file)]
        return drift.main([*argv, *files], brew=brew)

    return _run


@pytest.fixture
def report(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> Callable[[], dict]:
    def _report() -> dict:
        run("--json")
        data = json.loads(capsys.readouterr().out)
        return {
            key: [f"{f['kind']}:{f['name']}" for f in value]
            if isinstance(value, list)
            else value
            for key, value in data.items()
        }

    return _report


def test_report(report: Callable[[], dict]) -> None:
    assert report() == {
        "unlisted": ["cask:arc", "cask:zoom", "formula:jq"],
        "missing": [
            "cask:cursor",
            "cask:slack",
            "formula:git",
            "formula:vanished",
        ],
        "stale": ["cask:cursor", "cask:slack", "formula:vanished"],
        "ignored": 0,
    }


def test_add_keeps_lists_sorted(run: Callable[..., int], vars_file: Path) -> None:
    run("--add", "jq", "zoom")

    assert vars_file.read_text() == VARS.replace(
        "  - git\n", "  - git\n  - jq\n"
    ).replace("  - slack  # chat\n", "  - slack  # chat\n  - zoom\n")


@pytest.mark.parametrize("name", ["arc", "libfoo", "typo", "formula:zoom"])
def test_add_refuses(run: Callable[..., int], vars_file: Path, name: str) -> None:
    assert run("--add", name) == 1
    assert vars_file.read_text() == VARS


def test_ignored_names_are_hidden(
    run: Callable[..., int],
    report: Callable[[], dict],
    capsys: pytest.CaptureFixture[str],
) -> None:
    run("--ignore", "zoom", "formula:git")
    capsys.readouterr()

    result = report()

    assert (result["unlisted"], result["ignored"]) == (["cask:arc", "formula:jq"], 2)
    assert "formula:git" not in result["missing"]


def test_broken_names_cannot_be_ignored(
    report: Callable[[], dict], ignore_file: Path
) -> None:
    ignore_file.parent.mkdir()
    ignore_file.write_text("cursor  # still has to be renamed\n")

    assert "cask:cursor" in report()["stale"]


def test_brew_failure_is_not_read_as_gone(
    brew: FakeBrew, run: Callable[..., int], vars_file: Path
) -> None:
    vars_file.write_text(
        "common_homebrew_packages:\n  - git\ncommon_homebrew_cask_packages:\n"
    )

    def offline(*args: str) -> str:
        if args[:1] == ("info",) and "--formula" in args:
            raise subprocess.CalledProcessError(1, "brew", stderr="network down")
        return brew(*args)

    with pytest.raises(subprocess.CalledProcessError):
        drift.compare(brew=offline, vars_file=vars_file, ignore_file=Path("/none"))


def test_text_report_is_short(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    run()

    assert capsys.readouterr().out == (
        "Installed by hand, not listed (3)\n"
        "  formula: jq\n"
        "  cask: zoom\n"
        "  cask arc: disabled D (R)\n"
        "Listed, not installed (4)\n"
        "  formula: git vanished\n"
        "  cask: cursor slack\n"
        "Listed, needs a fix (3)\n"
        "  cask cursor: renamed to grok-build-app\n"
        "  cask slack: not found in Homebrew\n"
        "  formula vanished: not found in Homebrew\n"
    )


def test_repo_lists_are_sorted() -> None:
    lists = drift.read_lists(drift.VARS_FILE.read_text())

    assert lists == {kind: sorted(names) for kind, names in lists.items()}


def test_check_fails_on_a_missing_package(run: Callable[..., int]) -> None:
    assert run("--check") == 1


def test_check_passes_when_all_is_installed(
    run: Callable[..., int], vars_file: Path
) -> None:
    vars_file.write_text(
        "common_homebrew_packages:\n  - jq\ncommon_homebrew_cask_packages:\n  - zoom\n"
    )

    assert run("--check") == 0
