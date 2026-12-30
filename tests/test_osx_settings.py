from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest
import yaml

import drift
import osx_record
import osx_settings as settings

SETTINGS: Final[dict] = yaml.safe_load(
    (drift.REPO / "roles/common/vars/osx.yml").read_text()
)
GROUPS: Final[set[str]] = {
    task["vars"]["common_osx_tag"]
    for task in yaml.safe_load(
        (drift.REPO / "roles/common/tasks/osx-defaults.yml").read_text()
    )
    if "common_osx_tag" in task.get("vars", {})
}
TYPES: Final[dict[str, tuple[type, ...]]] = {
    "bool": (bool,),
    "int": (int,),
    "float": (int, float),
    "string": (str,),
}


def test_settings_are_well_formed() -> None:
    entries = SETTINGS["common_osx_defaults"]
    places = [(e.get("host"), e["domain"], e["key"]) for e in entries]

    assert len(places) == len(set(places))
    assert all(type(e["value"]) in TYPES[e["type"]] for e in entries)
    assert {e["tag"] for e in entries} <= GROUPS


LISTED: Final[str] = """# comment
common_osx_defaults:
  - {tag: dock, domain: com.apple.dock, key: tilesize, type: int, value: 49, restart: Dock}  # size

  - {tag: mouse, domain: a.mouse, key: MouseButtonMode, type: string, value: TwoButton}
  - {tag: mouse, domain: b.mouse, key: MouseButtonMode, type: string, value: TwoButton}
  - {tag: system, domain: NSGlobalDomain, key: speed, type: float, value: 0.8}

common_osx_hotkeys:
  - {id: 64, enabled: false, parameters: [32, 49, 1048576]}  # Spotlight search
"""  # noqa: E501


def hotkey(*, enabled: bool, modifier: int) -> dict:
    value = {"parameters": [32, 49, modifier], "type": "standard"}
    return {"enabled": enabled, "value": value}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    file = tmp_path / "osx.yml"
    file.write_text(LISTED)
    return file


@pytest.fixture
def mac() -> dict:
    """A Mac that matches the list."""
    return {
        "com.apple.dock": {"tilesize": 49},
        "a.mouse": {"MouseButtonMode": "TwoButton"},
        "b.mouse": {"MouseButtonMode": "TwoButton"},
        # `defaults` keeps floats in single precision.
        "NSGlobalDomain": {"speed": 0.800000011920929},
        settings.HOTKEYS: {
            "AppleSymbolicHotKeys": {"64": hotkey(enabled=False, modifier=1048576)}
        },
    }


@pytest.fixture
def export(mac: dict) -> Callable[..., dict]:
    return lambda domain, host: {} if host else mac.get(domain, {})


def test_a_matching_mac_has_no_differences(path: Path, export: Callable) -> None:
    assert settings.differing(path=path, export=export) == []


def test_changed_and_unset_values_differ(
    path: Path, mac: dict, export: Callable
) -> None:
    mac["com.apple.dock"] = {"tilesize": 36.5}
    del mac["b.mouse"]
    mac[settings.HOTKEYS]["AppleSymbolicHotKeys"]["64"]["enabled"] = True

    notes = [(c.key, c.note) for c in settings.differing(path=path, export=export)]

    assert notes == [
        ("tilesize", "49 -> 36.5"),
        ("MouseButtonMode", "TwoButton -> unset"),
        ("64", "off [32, 49, 1048576] -> on [32, 49, 1048576]"),
    ]


def test_unmanaged_is_what_is_not_as_on_a_fresh_mac(
    path: Path, mac: dict, export: Callable
) -> None:
    mac["com.apple.dock"] |= {"orientation": "left", "magnification": False}
    mac[settings.HOTKEYS]["AppleSymbolicHotKeys"] |= {
        "60": hotkey(enabled=False, modifier=262144),
        "61": hotkey(enabled=True, modifier=786432),
    }

    found = settings.unmanaged(path=path, export=export)

    assert [(c.key, c.tag) for c in found] == [
        ("orientation", "dock"),
        ("61", "hotkeys"),
    ]


def test_write_replaces_in_place_and_appends_by_tag(
    path: Path, mac: dict, export: Callable
) -> None:
    mac["com.apple.dock"] = {"tilesize": 36.5, "orientation": "left"}
    mac["NSGlobalDomain"] = {"speed": 1}
    mac[settings.HOTKEYS]["AppleSymbolicHotKeys"] = {
        "61": hotkey(enabled=True, modifier=786432),
        "64": hotkey(enabled=True, modifier=1048576),
    }
    changes = [
        *settings.differing(path=path, export=export),
        *settings.unmanaged(path=path, export=export),
    ]

    settings.write(path=path, changes=changes)

    text = path.read_text()
    assert "key: tilesize, type: float, value: 36.5, restart: Dock}  # size\n" in text
    assert "key: orientation, type: string, value: left, restart: Dock}\n\n" in text
    assert "key: speed, type: float, value: 1}\n" in text
    assert "enabled: true, parameters: [32, 49, 1048576]}  # Spotlight search\n" in text
    assert "enabled: true, parameters: [32, 49, 786432]}  # next input source\n" in text
    assert settings.differing(path=path, export=export) == []
    assert settings.unmanaged(path=path, export=export) == []


@pytest.mark.parametrize(
    "value", ["/Users/someone/Pictures", "someone@example.com", "x" * 40, ["a"]]
)
def test_private_looking_values_stay_out(
    path: Path, mac: dict, export: Callable, value: object
) -> None:
    mac["com.apple.dock"]["orientation"] = value
    changes = settings.unmanaged(path=path, export=export)

    assert changes[0].note == "bottom -> (hidden)"
    with pytest.raises(ValueError):
        settings.write(path=path, changes=changes)
    assert path.read_text() == LISTED


@pytest.mark.parametrize("value", ["Date Added", "yes", "1", True, 3, 0.25])
def test_written_values_read_back(value: object) -> None:
    assert yaml.safe_load(settings.scalar(value)) == value


@pytest.fixture
def record(path: Path, mac: dict, export: Callable) -> Callable[..., None]:
    """Run a recording in which `change` happens at the first prompt."""

    def _record(*, change: Callable[[], object], answer: str) -> None:
        answers = iter([change, answer])

        def ask(prompt: str) -> str:
            step = next(answers)
            return step if isinstance(step, str) else str(step())

        osx_record.record(
            export=export,
            domains=lambda host: [] if host else list(mac),
            ask=ask,
            path=path,
        )

    return _record


def test_record_shows_and_adds_the_change(
    record: Callable, path: Path, mac: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    def change() -> None:
        mac["com.apple.dock"] = {
            "tilesize": 49,
            "orientation": "left",
            "lastShowIndicatorTime": 5,
            "persistent-apps": [{"name": "Secret"}],
        }
        mac["NSGlobalDomain"] = {"speed": 0.8, "NSNavLastRootDirectory": "/Users/x"}

    record(change=change, answer="1")

    out = capsys.readouterr().out
    assert out.splitlines() == [
        "1. com.apple.dock orientation: unset -> left",
        "Also changed, not single values: com.apple.dock persistent-apps",
        "added com.apple.dock orientation: unset -> left",
    ]
    assert "key: orientation" in path.read_text()


def test_record_without_a_change(
    record: Callable, path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    record(change=lambda: None, answer="")

    assert capsys.readouterr().out == "Nothing changed.\n"
    assert path.read_text() == LISTED
