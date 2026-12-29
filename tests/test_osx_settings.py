from typing import Final

import yaml

import drift

SETTINGS: Final[dict] = yaml.safe_load(
    (drift.REPO / "roles/common/vars/osx.yml").read_text()
)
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
