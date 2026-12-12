"""
Tests for scripts/availability.py, which turns /var/log/network-watchdog.log
into an availability figure.

The watchdog only logs trouble: a failed check, an escalation, a recovery. A
healthy stretch leaves no lines at all, so downtime comes from pairing each
"consecutive failures: 1" with the "reachable again" or "rebooting" line that
ends it, and uptime is everything else in the window.

LOG_EXCERPT mirrors the real layout, snapshot blocks and all: the sections
the watchdog appends at each escalation carry untimestamped body lines (dmesg,
`systemctl status` output) that a naive parser would trip over. It's
hand-written with generic addresses, because the repo is public and a real log
carries the SSID and access-point addresses.
"""

import gzip
import importlib.util
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "availability.py"
WATCHDOG = Path(__file__).parent.parent / "scripts" / "network-watchdog.sh"

spec = importlib.util.spec_from_file_location("availability", SCRIPT)
assert spec and spec.loader
availability = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = availability  # dataclasses look their module up here
spec.loader.exec_module(availability)

LOG_EXCERPT = """\
2026-12-06 04:01:45 no default route yet; counting as a failure
2026-12-06 04:01:45 consecutive failures: 1
2026-12-06 04:04:52 no default route yet; counting as a failure
2026-12-06 04:04:52 consecutive failures: 2
2026-12-06 04:07:57 gateway 192.168.1.1 did not respond
2026-12-06 04:07:57 consecutive failures: 3
2026-12-06 04:07:57 ESCALATION: restarting networking (failures=3) -- snapshot follows
2026-12-06 04:07:57 [ip-addr]
1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN group default qlen 1000
    inet 127.0.0.1/8 scope host lo

2026-12-06 04:07:57 [dmesg-tail]
[ 4096.000000] wlan0: authentication with 00:00:5e:00:53:01 timed out
[ 4097.000000] hwmon hwmon1: Undervoltage detected!
[ 4098.000000] note: a kernel line that says rebooting and reachable again

2026-12-06 04:07:57 [network-manager-status]
● NetworkManager.service - Network Manager
     Active: active (running) since Sat 2026-12-05 22:15:38 PST; 5h 52min ago

2026-12-06 04:07:57 restarting networking via nmcli
2026-12-06 04:11:00 gateway 192.168.1.1 reachable again after 3 failed check(s); clearing failure count
2026-12-07 23:19:12 gateway 192.168.1.1 did not respond
2026-12-07 23:19:12 consecutive failures: 1
2026-12-07 23:22:15 consecutive failures: 2
2026-12-07 23:25:20 consecutive failures: 3
2026-12-07 23:28:16 consecutive failures: 4
2026-12-07 23:31:19 consecutive failures: 5
2026-12-07 23:34:23 consecutive failures: 6
2026-12-07 23:34:23 ESCALATION: network still down after a restart attempt; rebooting (failures=6) -- snapshot follows
"""

OUTAGE_START = datetime(2026, 12, 6, 4, 1, 45)
RECOVERED_AT = datetime(2026, 12, 6, 4, 11, 0)
REBOOT_OUTAGE_START = datetime(2026, 12, 7, 23, 19, 12)
REBOOTED_AT = datetime(2026, 12, 7, 23, 34, 23)


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


def test_a_recovery_ends_the_outage_it_pairs_with():
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    assert outages[0].start == OUTAGE_START
    assert outages[0].end == RECOVERED_AT
    assert outages[0].ended_in_reboot is False


def test_a_reboot_ends_the_outage_after_the_boot_settles():
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    assert len(outages) == 2
    assert outages[1].start == REBOOT_OUTAGE_START
    assert outages[1].end == REBOOTED_AT + timedelta(
        seconds=availability.BOOT_SETTLE_SECONDS
    )
    assert outages[1].ended_in_reboot is True


def test_snapshot_bodies_are_not_mistaken_for_log_events():
    # The dmesg line in the excerpt says "rebooting" and "reachable again".
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    assert [o.ended_in_reboot for o in outages] == [False, True]


def test_a_log_rotated_mid_outage_starts_the_outage_at_the_first_line_it_has():
    lines = [
        "2026-12-06 04:04:52 consecutive failures: 2",
        "2026-12-06 04:07:57 consecutive failures: 3",
        "2026-12-06 04:11:00 gateway 192.168.1.1 reachable again after 3 failed check(s); clearing failure count",
    ]
    outages = availability.parse_outages(lines)
    assert outages[0].start == at("2026-12-06 04:04:52")


def test_an_outage_still_running_when_the_log_ends_is_counted_to_now():
    lines = ["2026-12-06 04:01:45 consecutive failures: 1"]
    now = at("2026-12-06 04:10:00")
    outages = availability.parse_outages(lines, now=now)
    assert outages[0].end == now
    assert outages[0].ongoing is True


def test_an_empty_log_has_no_outages():
    assert availability.parse_outages([]) == []


def test_summary_counts_downtime_against_the_whole_window():
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    start = at("2026-12-06 00:00:00")
    end = at("2026-12-08 00:00:00")
    summary = availability.summarize(outages, start, end)
    down = (RECOVERED_AT - OUTAGE_START).total_seconds() + (
        REBOOTED_AT
        + timedelta(seconds=availability.BOOT_SETTLE_SECONDS)
        - REBOOT_OUTAGE_START
    ).total_seconds()
    assert summary.outages == 2
    assert summary.reboots == 1
    assert summary.down_seconds == down
    window = (end - start).total_seconds()
    assert summary.percent == pytest.approx(100 * (1 - down / window))


def test_worst_case_allows_for_each_outage_starting_before_its_first_failed_check():
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    summary = availability.summarize(
        outages, at("2026-12-06 00:00:00"), at("2026-12-08 00:00:00")
    )
    lag = 2 * availability.CHECK_INTERVAL_SECONDS
    window = (at("2026-12-08 00:00:00") - at("2026-12-06 00:00:00")).total_seconds()
    expected = 100 * (1 - (summary.down_seconds + lag) / window)
    assert summary.worst_case_percent == pytest.approx(expected)
    assert summary.worst_case_percent < summary.percent


def test_no_outages_is_fully_available():
    summary = availability.summarize(
        [], at("2026-12-06 00:00:00"), at("2026-12-07 00:00:00")
    )
    assert summary.percent == 100.0
    assert summary.worst_case_percent == 100.0


def test_an_outage_that_straddles_the_window_start_only_counts_the_part_inside():
    outages = availability.parse_outages(LOG_EXCERPT.splitlines())
    start = at("2026-12-06 04:06:00")  # five minutes into the first outage
    summary = availability.summarize(outages[:1], start, at("2026-12-07 00:00:00"))
    assert summary.down_seconds == (RECOVERED_AT - start).total_seconds()


def test_a_window_with_no_length_is_rejected():
    when = at("2026-12-06 00:00:00")
    with pytest.raises(ValueError):
        availability.summarize([], when, when)


def write_logs(tmp_path):
    older = tmp_path / "network-watchdog.log.1.gz"
    with gzip.open(older, "wt") as fh:
        fh.write(LOG_EXCERPT.split("2026-12-07")[0])
    current = tmp_path / "network-watchdog.log"
    current.write_text("2026-12-07" + LOG_EXCERPT.split("2026-12-07", 1)[1])
    return [older, current]


def test_the_report_reads_plain_and_gzipped_logs(tmp_path, capsys):
    paths = write_logs(tmp_path)
    code = availability.main([*map(str, paths), "--until", "2026-12-08 00:00:00"])
    out = capsys.readouterr().out
    assert code == 0
    assert "2 outages (1 ended in a reboot)" in out
    assert "available" in out


def test_default_log_paths_list_the_oldest_rotation_first(tmp_path):
    for name in (
        "network-watchdog.log",
        "network-watchdog.log.1.gz",
        "network-watchdog.log.2.gz",
    ):
        (tmp_path / name).touch()
    found = availability.default_log_paths(tmp_path)
    assert [p.name for p in found] == [
        "network-watchdog.log.2.gz",
        "network-watchdog.log.1.gz",
        "network-watchdog.log",
    ]


def test_exit_status_is_nonzero_when_the_worst_case_misses_the_target(tmp_path, capsys):
    paths = write_logs(tmp_path)
    # About 26 minutes down in a ~2-day window is ~99%, so 99.9 can't be met.
    code = availability.main(
        [*map(str, paths), "--until", "2026-12-08 00:00:00", "--target", "99.9"]
    )
    assert code == 1
    assert "target 99.9%: missed" in capsys.readouterr().out


def test_days_limits_the_window_to_the_most_recent_stretch(tmp_path, capsys):
    paths = write_logs(tmp_path)
    availability.main(
        [*map(str, paths), "--until", "2026-12-08 00:00:00", "--days", "1"]
    )
    out = capsys.readouterr().out
    assert "1 outage (1 ended in a reboot)" in out


def test_weekly_adds_one_line_per_week(tmp_path, capsys):
    paths = write_logs(tmp_path)
    availability.main([*map(str, paths), "--until", "2026-12-08 00:00:00", "--weekly"])
    assert "2026-W49" in capsys.readouterr().out


def test_no_logs_is_a_clear_error(tmp_path, capsys):
    code = availability.main([str(tmp_path / "missing.log")])
    assert code == 2
    assert "no outages" not in capsys.readouterr().out


def test_the_log_markers_it_parses_are_the_ones_the_watchdog_writes():
    """A reworded log line in the watchdog would silently zero the downtime."""
    script = WATCHDOG.read_text()
    assert 'log "consecutive failures: $FAILS"' in script
    assert "reachable again after" in script
    assert "ESCALATION: network still down after a restart attempt; rebooting" in script
