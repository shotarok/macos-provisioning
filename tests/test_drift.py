import json
import plistlib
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
    def __init__(self, caskroom: Path) -> None:
        self.caskroom = caskroom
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
        if args[0] == "--caskroom":
            return f"{self.caskroom}\n"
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
def brew(tmp_path: Path) -> FakeBrew:
    return FakeBrew(tmp_path / "Caskroom")


@pytest.fixture
def vars_file(tmp_path: Path) -> Path:
    path = tmp_path / "main.yml"
    path.write_text(VARS)
    return path


@pytest.fixture
def settings_file(tmp_path: Path) -> Path:
    path = tmp_path / "osx.yml"
    path.write_text("common_osx_defaults: []\ncommon_osx_hotkeys: []\n")
    return path


@pytest.fixture
def ignore_file(tmp_path: Path) -> Path:
    return tmp_path / "config" / "ignore"


@pytest.fixture
def private_file(tmp_path: Path) -> Path:
    return tmp_path / "config" / "Brewfile.private"


@pytest.fixture
def local_ignore_file(tmp_path: Path) -> Path:
    return tmp_path / "config" / "ignore.local"


@pytest.fixture
def apps_dir(tmp_path: Path) -> Path:
    path = tmp_path / "Applications"
    path.mkdir()
    return path


@pytest.fixture
def install_app(apps_dir: Path) -> Callable[..., None]:
    def _install(name: str, bundle_id: str, *, app_store: bool = False) -> None:
        contents = apps_dir / name / "Contents"
        (contents / "_MASReceipt").mkdir(parents=True)
        (contents / "Info.plist").write_bytes(
            plistlib.dumps({"CFBundleIdentifier": bundle_id})
        )
        if app_store:
            (contents / "_MASReceipt" / "receipt").touch()

    return _install


@pytest.fixture
def catalog() -> list[dict]:
    def app_cask(token: str, app: str) -> dict:
        artifact = {"app": [app], "target": f"/Applications/{app}"}
        return {"token": token, "artifacts": [artifact]}

    pkg_uninstall = [{"delete": "/Applications/Pkg.app"}]
    return [
        app_cask("slack", "Slack.app"),
        app_cask("rex-app", "Rex.app"),
        app_cask("rex-app@beta", "Rex.app"),
        {"token": "pkg-app", "artifacts": [{"uninstall": pkg_uninstall}]},
    ]


@pytest.fixture
def mac() -> dict:
    """The stored settings by domain; tests fill it."""
    return {}


@pytest.fixture
def run(
    brew: FakeBrew,
    catalog: list[dict],
    vars_file: Path,
    settings_file: Path,
    ignore_file: Path,
    local_ignore_file: Path,
    private_file: Path,
    apps_dir: Path,
    mac: dict,
) -> Callable[..., int]:
    def _run(*argv: str) -> int:
        files = ["--vars-file", str(vars_file), "--ignore-file", str(ignore_file)]
        settings = ["--settings-file", str(settings_file)]
        private = ["--private-file", str(private_file)]
        local = ["--local-ignore-file", str(local_ignore_file)]
        options = [*files, *settings, *private, *local, "--apps-dir", str(apps_dir)]
        receipts = {"Viewer.app": "com.example.pkg.viewer"}
        return drift.main(
            [*argv, *options],
            brew=brew,
            casks=lambda: catalog,
            receipt=lambda path: receipts.get(path.name),
            export=lambda domain, host: mac.get(domain, {}),
            domains=lambda host: [],
            ask=lambda prompt: "",
        )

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
        "apps": [],
        "app_store": [],
        "differs": [],
        "unmanaged": [],
        "ignored": 0,
    }


@pytest.fixture
def mac_with_apps(brew: FakeBrew, install_app: Callable[..., None]) -> None:
    brew.casks[1]["artifacts"] = [
        {"app": ["Zoom.app"]},
        {
            "uninstall": [
                {"quit": "us.zoom.helper", "pkgutil": r"com\.example\.pkg\..*"}
            ]
        },
    ]
    # An app an installed cask no longer names, and one its pkg installed.
    version = brew.caskroom / "zoom" / "1.0"
    version.mkdir(parents=True)
    (version / "Renamed Since.app").symlink_to("/nowhere")
    install_app("Renamed Since.app", "com.example.renamed")
    install_app("Viewer.app", "com.example.viewer")
    install_app(".Hidden.app", "com.example.hidden")
    (brew.caskroom.parent / "Applications" / "Phone.app" / "Wrapper").mkdir(
        parents=True
    )
    install_app("Zoom.app", "us.zoom")
    install_app("Zoom Helper.app", "us.zoom.helper")
    install_app("Safari.app", "com.apple.Safari")
    install_app("Store.app", "com.example.store", app_store=True)
    install_app("Rex.app", "com.example.rex")
    install_app("Slack.app", "com.example.slack")
    install_app("Pkg.app", "com.example.pkg")
    install_app("Homemade.app", "com.example.homemade")


@pytest.mark.usefixtures("mac_with_apps")
def test_apps_not_from_homebrew(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    run()

    out = capsys.readouterr().out
    assert out[out.index("Apps not from") :] == (
        "Apps not from Homebrew, the App Store or Apple (4)\n"
        "  Pkg.app: cask pkg-app\n"
        "  Rex.app: cask rex-app\n"
        "  Slack.app: cask slack (listed)\n"
        "  no cask: Homemade.app\n"
        "App Store apps (2)\n"
        "  Phone.app, Store.app\n"
    )
    assert "  cask slack: Slack.app is there, not from Homebrew\n" in out


@pytest.mark.usefixtures("mac_with_apps")
def test_add_the_cask_of_an_app(run: Callable[..., int], vars_file: Path) -> None:
    run("--add", "rex-app")

    assert "  - rex-app\n" in vars_file.read_text()


def test_unreadable_app_plist_is_still_listed(
    run: Callable[..., int],
    report: Callable[[], dict],
    install_app: Callable[..., None],
    apps_dir: Path,
) -> None:
    install_app("Odd.app", "unused")
    (apps_dir / "Odd.app" / "Contents" / "Info.plist").write_text("{ old = style; }")

    assert report()["apps"] == ["app:Odd.app"]


@pytest.mark.usefixtures("mac_with_apps")
def test_ignore_an_app(
    run: Callable[..., int],
    report: Callable[[], dict],
    capsys: pytest.CaptureFixture[str],
) -> None:
    run("--ignore", "app:Homemade.app")
    capsys.readouterr()

    assert "app:Homemade.app" not in report()["apps"]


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
        drift.compare(
            differs=[],
            unmanaged=[],
            brew=offline,
            casks=list,
            receipt=lambda _: None,
            vars_file=vars_file,
            private_file=Path("/none"),
            ignore_files=[],
            apps_dir=None,
        )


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


def test_optional_packages_are_neither_missing_nor_unlisted(
    report: Callable[[], dict], vars_file: Path
) -> None:
    vars_file.write_text(
        VARS + "common_homebrew_optional_packages:\n  - jq\n  - nope\n"
    )

    result = report()

    assert "formula:jq" not in result["unlisted"]
    assert "formula:nope" not in result["missing"]


# Made-up names: real private ones must never be in this repository.
PRIVATE: Final[str] = """# comment
tap "someone/tools"
brew "jq"
cask 'made-up-app', args: { appdir: "~/Applications" }
"""


@pytest.fixture
def private_list(private_file: Path, brew: FakeBrew) -> None:
    private_file.parent.mkdir()
    private_file.write_text(PRIVATE)
    brew.casks.append(cask("made-up-app"))


@pytest.mark.usefixtures("private_list")
def test_private_names_count_as_listed(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    run("--json")

    data = json.loads(capsys.readouterr().out)
    assert "jq" not in [f["name"] for f in data["unlisted"]]
    missing = {f["name"]: f["note"] for f in data["missing"]}
    assert missing["made-up-app"] == "private list"


def test_add_private_leaves_the_repository_list_alone(
    run: Callable[..., int], private_file: Path, vars_file: Path, brew: FakeBrew
) -> None:
    brew.casks.append(cask("made-up", full_token="someone/tools/made-up"))
    brew.installed.add("someone/tools/made-up")

    run("--add-private", "jq", "someone/tools/made-up")

    assert private_file.read_text() == (
        'brew "jq"\ncask "someone/tools/made-up", trusted: true\n'
    )
    assert vars_file.read_text() == VARS


def test_add_private_keeps_what_is_there(
    run: Callable[..., int], private_file: Path
) -> None:
    private_file.parent.mkdir()
    private_file.write_text('brew "made-up"')

    run("--add-private", "zoom")

    assert private_file.read_text() == 'brew "made-up"\ncask "zoom"\n'


@pytest.mark.parametrize(
    ("option", "written", "untouched"),
    [
        ("--ignore", "ignore", "ignore.local"),
        ("--only-here", "ignore.local", "ignore"),
    ],
)
def test_the_two_kinds_of_no(
    run: Callable[..., int],
    report: Callable[[], dict],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    option: str,
    written: str,
    untouched: str,
) -> None:
    run(option, "zoom")
    capsys.readouterr()

    assert (tmp_path / "config" / written).read_text() == "cask:zoom\n"
    assert not (tmp_path / "config" / untouched).exists()
    assert "cask:zoom" not in report()["unlisted"]


@pytest.mark.usefixtures("mac_with_apps")
def test_an_app_of_a_private_cask_is_marked(
    run: Callable[..., int], private_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    private_file.parent.mkdir()
    private_file.write_text('cask "rex-app"\n')

    run()

    out = capsys.readouterr().out
    assert "  Rex.app: cask rex-app (private list)\n" in out
    assert "  cask rex-app: private list, Rex.app is there, not from Homebrew\n" in out
    assert run("--add", "rex-app") == 1
