#!/usr/bin/env python3
"""
Estimate how often the Pi was reachable, from the network watchdog's log.

    network-availability                      # every retained log
    network-availability --days 7 --weekly    # the last week
    network-availability --target 99          # exit 1 if the worst case misses it

The watchdog (network-watchdog.sh) logs only trouble: each failed gateway
check, each escalation, and the recovery. A healthy stretch writes nothing,
so downtime is the time from a first failed check ("consecutive failures: 1")
to the line that ends it, and everything else in the window counts as up.

What this does not see: a hang that stops the watchdog too, and a web app or
CUPS that is down while the network is fine. It measures the network layer.

The estimate is optimistic by up to one check interval per outage, because an
outage starts somewhere in the interval before its first failed check. The
"worst case" figure adds that back, and the exit status uses it.

Standard library only: it runs under the Pi's system Python.
"""

from __future__ import annotations

import argparse
import gzip
import re
import statistics
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

LOG_DIR = Path("/var/log")
LOG_NAME = "network-watchdog.log"
GZIP_SUFFIX = ".gz"  # logrotate compresses rotated logs
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
WEEK_LABEL_FORMAT = "%G-W%V"  # ISO year and week, e.g. 2026-W49

# Must match network-watchdog.timer (OnUnitActiveSec=3min).
CHECK_INTERVAL_SECONDS = 180
# A watchdog reboot ends the outage once the Pi is back and passes a check.
BOOT_SETTLE_SECONDS = 90

DEFAULT_TARGET_PERCENT = 95.0
FULL_PERCENT = 100.0
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
SECONDS_PER_DAY = 86400
DAYS_PER_WEEK = 7

EXIT_OK = 0
EXIT_TARGET_MISSED = 1
EXIT_USAGE = 2

# The three lines network-watchdog.sh writes that bound an outage. They're
# matched after the timestamp only, so the untimestamped body of an
# escalation snapshot (dmesg, `systemctl status`) can't be mistaken for one.
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
FAILURE = re.compile(r"^consecutive failures: (\d+)$")
RECOVERY = re.compile(r"^gateway \S+ reachable again after ")
REBOOT = re.compile(
    r"^ESCALATION: network still down after a restart attempt; rebooting"
)

ROTATION = re.compile(r"\.(\d+)(?:\.gz)?$")


@dataclass(frozen=True)
class Outage:
    start: datetime
    end: datetime
    ended_in_reboot: bool = False
    ongoing: bool = False


@dataclass(frozen=True)
class Summary:
    outages: int
    reboots: int
    down_seconds: float
    percent: float
    worst_case_percent: float
    median_seconds: float
    longest_seconds: float


def parse_outages(lines: Iterable[str], now: datetime | None = None) -> list[Outage]:
    """Pair each first failed check with the line that ends its outage."""
    outages: list[Outage] = []
    started: datetime | None = None
    last_failure: datetime | None = None

    for raw in lines:
        match = LINE.match(raw.rstrip("\n"))
        if not match:
            continue
        when = datetime.strptime(match.group(1), TIMESTAMP_FORMAT)
        message = match.group(2)

        failure = FAILURE.match(message)
        if failure:
            first = int(failure.group(1)) == 1
            if started is not None and first and last_failure is not None:
                # The count restarted without a recovery line: the Pi was
                # power-cycled mid-outage. The last failure is all we know.
                outages.append(Outage(started, last_failure))
                started = None
            if started is None:
                started = when
            last_failure = when
        elif RECOVERY.match(message) and started is not None:
            outages.append(Outage(started, when))
            started = None
        elif REBOOT.match(message) and started is not None:
            settled = when + timedelta(seconds=BOOT_SETTLE_SECONDS)
            outages.append(Outage(started, settled, ended_in_reboot=True))
            started = None

    if started is not None and last_failure is not None:
        outages.append(Outage(started, now or last_failure, ongoing=True))
    return outages


def summarize(outages: Iterable[Outage], start: datetime, end: datetime) -> Summary:
    """Availability over [start, end], counting only the part of each outage inside it."""
    window = (end - start).total_seconds()
    if window <= 0:
        raise ValueError("the window must have a positive length")

    lengths: list[float] = []
    reboots = 0
    for outage in outages:
        clipped = (min(outage.end, end) - max(outage.start, start)).total_seconds()
        if clipped <= 0:
            continue
        lengths.append(clipped)
        reboots += outage.ended_in_reboot

    down = sum(lengths)
    worst_down = min(window, down + len(lengths) * CHECK_INTERVAL_SECONDS)
    return Summary(
        outages=len(lengths),
        reboots=reboots,
        down_seconds=down,
        percent=FULL_PERCENT * (1 - down / window),
        worst_case_percent=FULL_PERCENT * (1 - worst_down / window),
        median_seconds=statistics.median(lengths) if lengths else 0.0,
        longest_seconds=max(lengths, default=0.0),
    )


def default_log_paths(directory: Path = LOG_DIR) -> list[Path]:
    """Every retained watchdog log, oldest rotation first."""

    def age_order(path: Path) -> int:
        rotation = ROTATION.search(path.name)
        return -int(rotation.group(1)) if rotation else 0

    found = [
        p
        for p in directory.glob(f"{LOG_NAME}*")
        if p.name == LOG_NAME or ROTATION.search(p.name)
    ]
    return sorted(found, key=age_order)


def read_lines(path: Path) -> list[str]:
    opener = gzip.open if path.suffix == GZIP_SUFFIX else open
    with opener(path, "rt", errors="replace") as fh:
        return fh.read().splitlines()


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def report(summary: Summary, start: datetime, end: datetime, target: float) -> str:
    days = (end - start).total_seconds() / SECONDS_PER_DAY
    out = [
        f"Network availability, {start:%Y-%m-%d %H:%M} to {end:%Y-%m-%d %H:%M} ({days:.1f} days)"
    ]
    if summary.outages:
        out.append(
            f"  {plural(summary.outages, 'outage')} ({summary.reboots} ended in a reboot), "
            f"median {summary.median_seconds / SECONDS_PER_MINUTE:.0f} min, "
            f"longest {summary.longest_seconds / SECONDS_PER_MINUTE:.0f} min"
        )
    else:
        out.append("  no outages")
    out.append(
        f"  down about {summary.down_seconds / SECONDS_PER_HOUR:.1f} h => "
        f"{summary.percent:.1f}% available ({summary.worst_case_percent:.1f}% worst case)"
    )
    met = "met" if summary.worst_case_percent >= target else "missed"
    out.append(f"  target {target:g}%: {met}")
    return "\n".join(out)


def weekly_lines(outages: list[Outage], start: datetime, end: datetime) -> list[str]:
    monday = datetime.combine(
        (start - timedelta(days=start.weekday())).date(), datetime.min.time()
    )
    lines = []
    while monday < end:
        week_start = max(monday, start)
        week_end = min(monday + timedelta(days=DAYS_PER_WEEK), end)
        if week_end > week_start:
            week = summarize(outages, week_start, week_end)
            lines.append(
                f"  {week_start:{WEEK_LABEL_FORMAT}}: {plural(week.outages, 'outage')}, "
                f"{week.down_seconds / SECONDS_PER_HOUR:.1f} h down, {week.percent:.1f}% available"
            )
        monday += timedelta(days=DAYS_PER_WEEK)
    return lines


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Estimate network availability from the watchdog log."
    )
    parser.add_argument(
        "logs",
        nargs="*",
        type=Path,
        help=f"log files, oldest first (default: every {LOG_NAME}* in {LOG_DIR})",
    )
    parser.add_argument(
        "--days",
        type=float,
        help="only the most recent N days (default: everything retained)",
    )
    parser.add_argument(
        "--until",
        help=f"end of the window, as '{TIMESTAMP_FORMAT.replace('%', '')}' (default: now); for logs copied off the Pi",
    )
    parser.add_argument(
        "--target",
        type=float,
        default=DEFAULT_TARGET_PERCENT,
        help="availability target in percent; exit 1 if the worst case misses it",
    )
    parser.add_argument(
        "--weekly", action="store_true", help="add one line per ISO week"
    )
    args = parser.parse_args(argv)

    paths = args.logs or default_log_paths()
    unreadable = [p for p in paths if not p.is_file()]
    if not paths or unreadable:
        names = ", ".join(map(str, unreadable)) or str(LOG_DIR / f"{LOG_NAME}*")
        print(f"no log files found: {names}", file=sys.stderr)
        return EXIT_USAGE

    end = (
        datetime.strptime(args.until, TIMESTAMP_FORMAT)
        if args.until
        else (now or datetime.now())
    )
    lines = [line for path in paths for line in read_lines(path)]
    stamps = [m.group(1) for m in map(LINE.match, lines) if m]
    if args.days is not None:
        start = end - timedelta(days=args.days)
    elif stamps:
        start = datetime.strptime(stamps[0], TIMESTAMP_FORMAT)
    else:
        print("the logs have no entries, so there is nothing to measure")
        return EXIT_OK

    outages = parse_outages(lines, now=end)
    summary = summarize(outages, start, end)
    print(report(summary, start, end, args.target))
    if args.weekly:
        print("\n".join(weekly_lines(outages, start, end)))
    return EXIT_OK if summary.worst_case_percent >= args.target else EXIT_TARGET_MISSED


if __name__ == "__main__":
    sys.exit(main())
