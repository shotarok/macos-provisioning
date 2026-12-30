import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Final

import pytest

REPO: Final[Path] = Path(__file__).resolve().parent.parent

FAKE_TART: Final[str] = """#!/bin/sh
echo "$@" >>"$CALLS"
case "$1 $2" in
  "list --quiet") echo provisioning-base; echo "${EXISTING_VM:-}" ;;
  "list --format") echo "[{\\"Running\\" : ${RUNNING:-false}}]" ;;
  ip*) echo 192.0.2.1 ;;
  run*) sleep 2 ;;
esac
"""

FAKE_DATE: Final[str] = """#!/bin/bash
[ "$*" = +%H%M ] && echo "${NOW:-1200}"
"""
FAKE_SSH: Final[str] = """#!/bin/sh
for argument; do last=$argument; done
case $last in
  -s) input=$(cat); printf '%s\n' "$input" | tail -1 >>"$CALLS.scripts" ;;
  *tar*) cat >/dev/null; input=$last ;;
  *) input=$last ;;
esac
case "$input" in *"${FAIL_ON:-nothing fails}"*) exit 1 ;; esac
case "$input" in
  *"${HANG_ON:-nothing hangs}"*) echo >>"$CALLS.hanging"; sleep 30 ;;
esac
"""


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    (path / "scripts").mkdir(parents=True)
    (path / "scripts" / "drift.py").touch()
    (path / "uv.lock").touch()
    shutil.copy2(REPO / "test-local.sh", path)
    for command in (
        ["init", "--quiet"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "t"],
    ):
        subprocess.run(["git", "-C", str(path), *command], check=True)
    return path


@pytest.fixture
def calls(tmp_path: Path) -> Path:
    return tmp_path / "calls"


@pytest.fixture
def start(
    tmp_path: Path, checkout: Path, calls: Path
) -> Callable[..., subprocess.Popen[str]]:
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name, script in (("tart", FAKE_TART), ("ssh", FAKE_SSH), ("date", FAKE_DATE)):
        (binaries / name).write_text(script)
        (binaries / name).chmod(0o755)

    def _start(*argv: str, **env: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [str(checkout / "test-local.sh"), *argv],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            env={
                **os.environ,
                "PATH": f"{binaries}:{os.environ['PATH']}",
                "HOME": str(tmp_path),
                "CALLS": str(calls),
                "PROVISIONING_QUIET_HOURS": "",
                **env,
            },
        )

    return _start


@pytest.fixture
def test_local(
    start: Callable[..., subprocess.Popen[str]],
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def _run(*argv: str, **env: str) -> subprocess.CompletedProcess[str]:
        process = start(*argv, **env)
        out, err = process.communicate()
        return subprocess.CompletedProcess(argv, process.returncode, out, err)

    return _run


def vm_calls(calls: Path) -> list[str]:
    lines = calls.read_text().splitlines() if calls.exists() else []
    return [line.split()[0] for line in lines if not line.startswith(("list", "ip"))]


def test_pass_deletes_the_clone(
    test_local: Callable[..., subprocess.CompletedProcess[str]], calls: Path
) -> None:
    result = test_local()

    assert (result.returncode, vm_calls(calls)) == (
        0,
        ["clone", "run", "stop", "delete"],
    )


def test_another_commit(
    test_local: Callable[..., subprocess.CompletedProcess[str]], checkout: Path
) -> None:
    git = ["git", "-C", str(checkout), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "rm", "-q", "uv.lock", "scripts/drift.py"], check=True)
    subprocess.run([*git, "commit", "-qm", "before uv"], check=True)

    current, earlier = test_local(), test_local("--ref", "HEAD~1")

    assert "Homebrew and ansible" in current.stdout
    assert "Homebrew and uv" in earlier.stdout
    assert "nothing listed missing" not in current.stdout
    assert "nothing listed missing" in earlier.stdout


def test_vm_scripts_cannot_be_eaten_by_stdin(
    test_local: Callable[..., subprocess.CompletedProcess[str]], calls: Path
) -> None:
    test_local()

    endings = calls.with_name(f"{calls.name}.scripts").read_text().splitlines()
    assert set(endings) == {"main </dev/null"}


def test_failure_deletes_the_clone(
    test_local: Callable[..., subprocess.CompletedProcess[str]], calls: Path
) -> None:
    result = test_local(FAIL_ON="second.log")

    assert result.returncode == 1
    assert "second run, changed=0    FAILED" in result.stdout
    assert vm_calls(calls)[-1] == "delete"


def test_ctrl_c_deletes_the_clone(
    start: Callable[..., subprocess.Popen[str]], calls: Path
) -> None:
    process = start(HANG_ON="ansible-playbook")
    hanging = calls.with_name(f"{calls.name}.hanging")
    deadline = time.monotonic() + 20
    while not hanging.exists():
        assert time.monotonic() < deadline
        time.sleep(0.05)

    os.killpg(process.pid, signal.SIGINT)
    process.communicate(timeout=20)

    assert (process.returncode, vm_calls(calls)[-1]) == (130, "delete")


def test_keep(
    test_local: Callable[..., subprocess.CompletedProcess[str]], calls: Path
) -> None:
    test_local("--keep")

    assert vm_calls(calls) == ["clone", "run"]


@pytest.mark.parametrize(
    "env", [{"RUNNING": "true"}, {"EXISTING_VM": "provisioning-test"}]
)
def test_one_vm_at_a_time(
    test_local: Callable[..., subprocess.CompletedProcess[str]],
    calls: Path,
    env: dict[str, str],
) -> None:
    assert (test_local(**env).returncode, vm_calls(calls)) == (2, [])


@pytest.mark.parametrize(
    ("window", "now", "expected"),
    [
        ("05:00-09:00", "0459", 0),
        ("05:00-09:00", "0859", 3),
        ("05:00-09:00", "0900", 0),
        ("23:00-06:00", "2300", 3),
        ("23:00-06:00", "0559", 3),
        ("23:00-06:00", "0600", 0),
    ],
)
def test_quiet_hours(
    test_local: Callable[..., subprocess.CompletedProcess[str]],
    window: str,
    now: str,
    expected: int,
) -> None:
    assert test_local(PROVISIONING_QUIET_HOURS=window, NOW=now).returncode == expected


def test_force_ignores_quiet_hours(
    test_local: Callable[..., subprocess.CompletedProcess[str]], calls: Path
) -> None:
    quiet = {"PROVISIONING_QUIET_HOURS": "05:00-07:00", "NOW": "0600"}

    assert (test_local(**quiet).returncode, vm_calls(calls)) == (3, [])
    assert test_local("--force", **quiet).returncode == 0
