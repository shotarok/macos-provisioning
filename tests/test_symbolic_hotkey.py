import plistlib

import pytest

import symbolic_hotkey as hotkey


class Exit(Exception):
    pass


class FakeModule:
    def __init__(self, *, stored: dict, check_mode: bool) -> None:
        self.params = {"id": 64, "enabled": False, "parameters": [32, 49, 1048576]}
        self.stored = stored
        self.check_mode = check_mode
        self.writes: list[list[str]] = []

    def run_command(self, args: list[str], **options: object) -> tuple:
        if args[1] == "export":
            return 0, plistlib.dumps(self.stored), b""
        self.writes.append(args)
        return 0, "", ""

    def exit_json(self, *, changed: bool) -> None:
        raise Exit(changed)


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch):
    def _run(*, stored: dict, check_mode: bool) -> tuple[bool, list]:
        module = FakeModule(stored=stored, check_mode=check_mode)
        monkeypatch.setattr(hotkey, "AnsibleModule", lambda **_: module)
        with pytest.raises(Exit) as done:
            hotkey.main()
        return done.value.args[0], module.writes

    return _run


WANTED: dict = hotkey.entry_of(enabled=False, parameters=[32, 49, 1048576])


def test_writes_only_its_entry(run) -> None:
    changed, writes = run(stored={}, check_mode=False)

    assert changed
    assert writes[0][3:6] == ["AppleSymbolicHotKeys", "-dict-add", "64"]
    assert plistlib.loads(f"<plist>{writes[0][6]}</plist>".encode()) == WANTED


@pytest.mark.parametrize(
    ("stored", "check_mode", "changed"),
    [
        ({"AppleSymbolicHotKeys": {"64": WANTED}}, False, False),
        ({"AppleSymbolicHotKeys": {"64": {**WANTED, "enabled": True}}}, True, True),
    ],
)
def test_no_write(run, stored: dict, check_mode: bool, changed: bool) -> None:
    assert run(stored=stored, check_mode=check_mode) == (changed, [])
