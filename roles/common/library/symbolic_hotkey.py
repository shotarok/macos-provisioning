#!/usr/bin/python
"""Set one entry of com.apple.symbolichotkeys and leave the others alone."""

from __future__ import annotations

import plistlib
from typing import Final

from ansible.module_utils.basic import AnsibleModule

DOMAIN: Final[str] = "com.apple.symbolichotkeys"
KEY: Final[str] = "AppleSymbolicHotKeys"


def entry_of(*, enabled: bool, parameters: list[int]) -> dict:
    value = {"parameters": parameters, "type": "standard"}
    return {"enabled": enabled, "value": value}


def fragment(entry: dict) -> str:
    """`defaults` takes a bare plist element, not a whole document."""
    document = plistlib.dumps(entry).decode()
    return document.split('<plist version="1.0">')[1].removesuffix("</plist>\n").strip()


def main() -> None:
    module = AnsibleModule(
        argument_spec={
            "id": {"type": "int", "required": True},
            "enabled": {"type": "bool", "required": True},
            "parameters": {"type": "list", "elements": "int", "required": True},
        },
        supports_check_mode=True,
    )
    number = str(module.params["id"])
    wanted = entry_of(
        enabled=module.params["enabled"], parameters=module.params["parameters"]
    )
    # A domain that does not exist yet exports as an empty dict.
    _, exported, _ = module.run_command(
        ["/usr/bin/defaults", "export", DOMAIN, "-"], check_rc=True, encoding=None
    )
    changed = plistlib.loads(exported).get(KEY, {}).get(number) != wanted
    if changed and not module.check_mode:
        module.run_command(
            ["/usr/bin/defaults", "write", DOMAIN, KEY, "-dict-add", number]
            + [fragment(wanted)],
            check_rc=True,
        )
    module.exit_json(changed=changed)


if __name__ == "__main__":
    main()
