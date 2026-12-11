"""
Tests for scripts/headless-boot.sh.

The Pi this runs on is often installed from the desktop image. The desktop
session pulls in a panel, PackageKit (which refreshed its package cache for
38 seconds on a Pi 2 during an outage), colord and udisks2, none of which a
print server uses. Booting to the text console avoids all of it.

Like the network watchdog's tests, this puts a fake systemctl on PATH and
runs the real script against it.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "headless-boot.sh"
INSTALL = Path(__file__).parent.parent / "scripts" / "install.sh"

SYSTEMCTL = """\
#!/usr/bin/env bash
echo "systemctl $*" >> "$CALL_LOG"
if [[ "$1" == "get-default" ]]; then
    echo "${FAKE_DEFAULT_TARGET:-graphical.target}"
fi
exit 0
"""


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "systemctl"
    stub.write_text(SYSTEMCTL)
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    call_log = tmp_path / "calls.log"
    call_log.touch()
    e = dict(os.environ)
    e["PATH"] = f"{bin_dir}{os.pathsep}{e['PATH']}"
    e["CALL_LOG"] = str(call_log)
    e.pop("HEADLESS", None)
    return e


def run(env):
    result = subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=10
    )
    assert result.returncode == 0, result.stderr
    return result


def calls(env):
    return Path(env["CALL_LOG"]).read_text()


def test_a_desktop_boot_target_is_switched_to_the_console(env):
    env["FAKE_DEFAULT_TARGET"] = "graphical.target"
    result = run(env)
    assert "systemctl set-default multi-user.target" in calls(env)
    assert "next reboot" in result.stdout


def test_it_does_not_stop_the_running_desktop(env):
    env["FAKE_DEFAULT_TARGET"] = "graphical.target"
    run(env)
    assert "isolate" not in calls(env)
    assert "stop" not in calls(env)


def test_a_console_boot_target_is_left_alone(env):
    env["FAKE_DEFAULT_TARGET"] = "multi-user.target"
    run(env)
    assert "set-default" not in calls(env)


def test_headless_zero_keeps_the_desktop(env):
    env["FAKE_DEFAULT_TARGET"] = "graphical.target"
    env["HEADLESS"] = "0"
    result = run(env)
    assert "set-default" not in calls(env)
    assert "HEADLESS=0" in result.stdout


def test_install_runs_it():
    assert "scripts/headless-boot.sh" in INSTALL.read_text()
