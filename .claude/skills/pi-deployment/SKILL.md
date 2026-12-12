---
name: pi-deployment
description: Installing and running the label server on the Raspberry Pi, plus the hardware failure modes this setup is prone to. Use this whenever you touch scripts/install.sh, the systemd units, the udev rules, scripts/testprint.sh, or diagnose "nothing prints", "the Pi vanished from the network", "can't ssh into the Pi", "the printer stopped responding", or labels coming out misaligned. Also read it before handing the user any command that runs `sudo` on the Pi over ssh (installing, updating, rebooting). Read this before adding a runtime dependency — the Pi 2 constrains what can be installed.
---
<!-- component-paths: scripts/install.sh scripts/airprint.sh scripts/testprint.sh scripts/network-watchdog.sh scripts/network-watchdog.logrotate scripts/network-watchdog.service scripts/network-watchdog.timer scripts/wifi-powersave-off.service scripts/99-labelprinter.rules scripts/avahi-hostname-stability.conf scripts/labelserver.service scripts/availability.py scripts/headless-boot.sh tests/test_network_watchdog.py tests/test_service_config.py tests/test_dependencies.py tests/test_availability.py tests/test_headless_boot.py -->

# Deploying on the Pi

## Overview

Target: Raspberry Pi 2 (armv7, 32-bit, 1 GB RAM), Raspberry Pi OS, USB wifi
dongle, printer on USB. The deployed Pi runs Trixie (Debian 13) with Python
3.13.5, checked over ssh on 2026-12-10, and was installed from the desktop
image; `install.sh` makes it boot to the console.

```bash
sudo ./scripts/install.sh
```

Idempotent — safe to re-run after any change. `QUEUE=` and `APP_USER=`
override the defaults.

This component owns installing, the systemd units and udev rules, and the
hardware and network failure modes. The queue and PPD it creates belong to
`cups-print-chain`.

## How it works

### What install.sh does

Packages → `labelserver` system user (in `lpadmin`) → app to `/opt/labelserver`
→ filter and PPD into the CUPS directories → queue against the first USB
printer found → CUPS LAN sharing → AirPrint record → systemd service → udev and
wifi tweaks → the watchdogs → the `network-availability` report → a text-console
boot target (`scripts/headless-boot.sh`; `HEADLESS=0` keeps the desktop, and it
takes effect at the next boot).

If no USB printer is detected it warns and continues, so the rest of the setup
still completes. Plug the printer in and re-run.

Also creates `/opt/labelserver/data` (where the mail history sqlite file
lives -- see the mail-intake skill) and, if it doesn't already exist,
`/etc/labelserver/mail.env` from `scripts/mail.env.example`. That file is
never overwritten on a re-run, so filling it in and re-running `install.sh`
later is safe -- your credentials survive. It ships with everything
commented out, so mail polling is off until someone edits it in.

### The Pi 2 constrains dependencies

The venv is created with `--system-site-packages` so it reuses the **apt** builds
of numpy and Pillow. Compiling those from source on a Pi 2 takes a very long
time. Before adding a runtime dependency, check it has an armv7 wheel or an apt
package — `pypdfium2` was chosen partly because it publishes
`manylinux_2_17_armv7l`.

A new runtime dependency goes in **both** `requirements.txt` (what the Pi installs)
and `pyproject.toml` (what `uv.lock` is built from, for CI and development);
`tests/test_dependencies.py` fails if they differ. The Pi itself still resolves
from `requirements.txt`'s `>=` floors and apt, so it can run versions CI never
tested (TECH-DEBT TD-3).

The CUPS filter is a separate case: it runs as the `lp` user under the **system**
Python, not the venv. Its imports must be satisfied system-wide, which is why
`python3-numpy` is an apt dependency and `install.sh` verifies `import numpy`
before finishing.

### The service

`labelserver.service` runs gunicorn (1 worker, 4 threads -- see the
`label-web-app` skill for why it's stuck at one worker) on port 80 as an
unprivileged user, using `AmbientCapabilities=CAP_NET_BIND_SERVICE` to bind the
low port without running as root. Hardened with `ProtectSystem=full`,
`NoNewPrivileges` and a `MemoryMax` of 512M. Deliberately `full`, not
`strict` -- `strict` plus a `ReadWritePaths` entry for the mail database
directory looked correctly configured in every way `systemctl show` and
plain `ls`/`touch` could confirm, and still failed with "unable to open
database file" on a real Pi (see the `mail-intake` skill for the full
story). `full` only touches `/usr`, `/boot` and `/etc`, so both `/run`
(the CUPS socket) and `/opt` (the app and its mail database) just work
without needing `ReadWritePaths` at all.

```bash
systemctl status labelserver
journalctl -u labelserver -f
curl -s localhost/healthz
```

### Measuring availability

`network-availability` (installed from `scripts/availability.py`) turns the
network watchdog's log into an availability figure. The watchdog logs only
trouble, so downtime is the time from each first failed check to the recovery
or reboot line that ends it, and the rest of the window counts as up.

```bash
network-availability                    # every retained log (8 weeks)
network-availability --days 7 --weekly  # the last week, one line per week
network-availability --target 99        # exit 1 if the worst case misses it
```

- **Worst case.** An outage starts somewhere in the 3 minutes before its first
  failed check, so the plain figure is optimistic by up to that much per outage.
  The "worst case" adds it back, and `--target` is judged against it.
- **What it can't see.** A hang that stops the watchdog too, and CUPS or the web
  app being down while the network is up (TD-8). It measures the network layer.
- **Logs copied off the Pi** take `--until 'YYYY-MM-DD HH:MM:SS'` so the window
  doesn't run to your clock.
- **The log lines are a contract.** `tests/test_availability.py` checks the
  script still writes the three lines this parses, so rewording one in
  `network-watchdog.sh` fails a test instead of silently reading as 100%.

Baselines, to compare against: 2026-10-11 to 2026-12-10, 240 outages, 96.7%
available (95.9% worst case); the 7 days to 2026-12-11, 96.3% (95.5% worst case).

### Running commands on the Pi over ssh

The Pi is `mike@label-printer-server.local` and the checkout is `~/printer-server`
(confirmed 2026-12-11), so put both in the command. Never leave them as
placeholders. Read-only commands need nothing special:
`ssh mike@label-printer-server.local 'vcgencmd get_throttled'`.

**`sudo` over a plain `ssh host '...'` fails.** ssh runs a remote command with no
terminal, and sudo needs one to ask for a password: `sudo: a terminal is
required to read the password`. It stopped
`ssh mike@label-printer-server.local 'cd printer-server && git pull && sudo ./scripts/install.sh && sudo reboot'`
on 2026-12-11. The `&&` meant nothing after it ran, so the install and the reboot
never happened, but the `git pull` before it had. Don't hand the user a command
of that form, and don't run one: you have no password, and you must not ask for
one in chat or type one in.

Use one of these two instead, and say that it will ask for the password.

**A. Prompt once on the Mac and pass it to `sudo -S` (recommended).** One line, so
it can be pasted or run as it stands:

```bash
printf 'sudo password on the Pi: '; read -rs PW; echo; ssh -n mike@label-printer-server.local 'cd printer-server && git pull' && printf '%s\n' "$PW" | ssh mike@label-printer-server.local "cd printer-server && sudo -S -p '' sh -c './scripts/install.sh && reboot'"; unset PW
```

- **It has to stay one line.** Pasted as several lines, the shell's `read` takes
  the next line as the password.
- **`read -rs` with no `-p`.** It works in bash and zsh. In zsh `read -p` reads
  from a coprocess instead of printing a prompt, so the prompt is a separate
  `printf`.
- **The password never appears in arguments or shell history.** It sits in `PW`
  for the length of the command, travels as stdin over the encrypted connection,
  and `unset PW` drops it. `-p ''` stops sudo printing its own prompt.
- **One `sudo` runs the install and the reboot,** so the password is read once and
  nothing relies on a second `sudo` reusing it.
- **`git pull` stays outside `sudo`,** so the checkout stays owned by `mike`.
- **A wrong password stops it before the reboot.** The ssh session also ends when
  `reboot` runs, so a closed-connection message and a non-zero exit are expected.

**B. Type the password at sudo's own prompt.** `-t` gives the remote command a
terminal, so sudo can ask. It's the simpler of the two and the password never
enters a shell variable:

```bash
ssh -t mike@label-printer-server.local 'cd printer-server && git pull && sudo ./scripts/install.sh && sudo reboot'
```

After the reboot (about two minutes), confirm what the install changed. The boot
target should read `multi-user.target`, and `network-availability` only exists
once the install has run:

```bash
ssh mike@label-printer-server.local 'systemctl get-default; network-availability --days 1'
```

### Verifying a fresh install

1. `lpstat -p labels` — queue exists and is idle
2. `./scripts/testprint.sh --raw` — hardware works
3. `./scripts/testprint.sh` — CUPS works
4. Upload a real carrier PDF through the web page and check the preview
5. Print from a Mac, then an iPhone — proves sharing and Avahi
6. **Reboot and repeat 1-5.** Most of this is boot-time wiring, and a reboot is
   the only honest test of it.

### Diagnosing "the Pi is unreachable"

Cheapest checks first, before assuming the worst:

1. **Plug an Ethernet cable into the Pi's built-in port**, straight to the
   router. This isolates "wifi didn't reconnect" from "the Pi is hung" in one
   step — if it shows up wired, everything downstream is fine and the wifi
   dongle is the problem.
2. **From another machine, check what's actually advertised**, not just the
   hostname: `ping <host>.local` failing only proves DNS/mDNS resolution
   failed. Browsing mDNS service types (e.g. `dns-sd -B _ssh._tcp local.` on a
   Mac, a few seconds is enough) tells you more — if *nothing* comes back, not
   even `_ssh._tcp`, the whole network stack never came up, since `sshd`
   doesn't depend on this app at all. If only `_http._tcp`/`_ipp._tcp` are
   missing, it's app- or CUPS-specific instead; see the `cups-print-chain`
   skill.
3. **Once you're back in** (via Ethernet, a monitor, or after a manual power
   cycle), read the trail the watchdogs left before doing anything else:
   - `journalctl -b -1 -e` — the previous boot's last messages. This is the
     only way to see what led up to a hang, and only works because `install.sh`
     made the journal persistent; on an older install it may be empty.
   - `/var/log/network-watchdog.log` — did the network watchdog fire? Each
     escalation entry has a snapshot (`ip addr`, `iw link`, `rfkill`, `dmesg`)
     captured at the moment it gave up, which usually shows whether the
     dongle actually lost association or something else was going on.
   - `network-availability --days 7 --weekly` -- how often this happens, not
     just that it did, and `vcgencmd get_throttled` -- anything but `0x0` means
     the supply sagged (`0x50005` is under-voltage and throttled right now).
   - `systemctl status wifi-powersave-off network-watchdog.timer` — confirms
     both are actually active on this Pi. If either watchdog was added after
     the last `install.sh` run, it won't be running yet.
4. **If it came back on its own with no watchdog entries at all**, the
   watchdogs likely aren't installed on this Pi yet, or the outage was too
   short to hit their thresholds (a few minutes for the network watchdog,
   ~10 for the hardware one) — re-run `sudo ./scripts/install.sh` and reboot
   once to make sure they're wired up before the next outage.
5. **If nothing above explains it and repeated reboots don't help**, suspect
   the SD card itself: pull it, run `fsck` on another machine, or reflash.

### Diagnosing "nothing prints"

Start by splitting the stack in half:

```bash
./scripts/testprint.sh --raw
```

This writes TSPL straight to `/dev/usb/lp0` — no CUPS, no filter, no queue. The
test label has a full border, corner boxes and a centre bar, so alignment
problems are visible at a glance.

- **A label comes out** → the printer, cable and power are fine. The problem is
  the queue or the filter; see the `cups-print-chain` skill.
- **Nothing comes out** → printer, cable or power. Check `ls -l /dev/usb/`.

Without `--raw` the same label goes through the queue with `lp -o raw`, which
tests CUPS while still bypassing the filter — useful for narrowing further.

### Tuning against real stock

Three things can only be settled with the printer in hand, and all three are
configuration rather than code:

| Symptom | Fix |
|---|---|
| Labels creep or come out short | `GAP 3 mm` assumes gap-separated stock. Set Media Tracking to Continuous for continuous rolls. |
| Print sits off-centre | Horizontal/Vertical Offset options on the queue; they feed TSPL `REFERENCE`. |
| Too faint or too scorched | Darkness (0-15), per job from the web app or as a queue default. |

Resist changing constants in `tspl.py` for these — the PPD options exist so the
same code serves different stock.

## Gotchas

### Six failure modes worth knowing about

These are the ones that cost an evening if you don't know them.

**The Pi drops off the network several times a day, and power is the prime
suspect.** From 2026-10-11 to 2026-12-10 the watchdog logged 240 outages (about
4 a day, median 9 minutes, 101 ending in a reboot): 96.7% available, 95.9% worst
case. `vcgencmd get_throttled` read `0x50005` (under-voltage and throttled right
now) five minutes after a boot, and one 5.5 hour boot logged 602
`Undervoltage detected!` lines at near-idle load, so the supply or cable sags.
The same snapshots show the dongle (Edimax EW-7811Un, RTL8188CUS) losing its
access point in 85% of them and timing out on authentication in 59%, while it
hops among three mesh access points. Under-voltage is in 99% of snapshots but is
near-constant, so the logs can't separate power from wifi roaming. Ethernet
(`eth0`, the built-in port, currently unplugged) removes both causes, and a
proper supply with a short cable removes the first. Check power with
`vcgencmd get_throttled` (want `0x0`) and the effect with `network-availability`.
The watchdogs only shorten each outage; they can't fix the cause (TD-6, TD-7).

**The Pi disappears from the network after being idle.** USB wifi dongles sleep,
and the link only comes back when something on the Pi sends traffic outward — so
it looks dead from every other device. `wifi-powersave-off.service` disables
power saving on every `wl*` interface at boot. Check with
`systemctl status wifi-powersave-off`.

**The wifi dongle fails to reassociate after a cold boot.** Separate from the
idle-sleep case above: after a power event, the dongle can come up without
ever getting back onto the network, and a `systemctl status` on the Pi itself
would show everything healthy since only the link is down. This is
distinguishable from an app-level problem because it takes *everything* down —
including `sshd`, which doesn't depend on the labelserver app — not just the
web app. `network-watchdog.timer` pings the gateway every few minutes and
escalates: restart networking, then reboot if that doesn't bring it back.
Every check and every escalation is logged to `/var/log/network-watchdog.log`
on disk (rotated weekly, 8 kept), with a diagnostic snapshot -- `ip addr`,
`iw link`, `rfkill`, a `dmesg` tail, NetworkManager status -- captured at the
moment of each restart or reboot. That file is what to pull up first after a
recovery: it shows what the link looked like right when the watchdog gave up
on it, not just that it happened.

**The Pi renames itself off `label-printer-server.local` after a reboot.**
`avahi-daemon.service` ships with no ordering against the network at all --
it starts as part of `multi-user.target` and can begin probing for the
hostname while `wlan0` is still associating. If a cached record from before
the reboot is still live somewhere on the LAN, avahi loses that race and
renames itself `label-printer-server-2`, `-3`, and so on, sticking with the
suffix until the next restart. `install.sh` now installs
`avahi-hostname-stability.conf` (`After=network-online.target` plus an
`ExecStartPre` that kills any wedged avahi process first) and turns off
`use-ipv6` in `avahi-daemon.conf`, since IPv6 privacy-address churn on
`wlan0` was happening in the same window as the renames and this box is only
ever discovered over IPv4 on the LAN anyway. Confirm the current name with
`hostname` and `systemctl status avahi-daemon` (its process title shows
`avahi-daemon: running [name]`); `journalctl -u avahi-daemon | grep -i
conflict` shows whether and when it last happened.

**The printer stops responding after being idle.** Cheap thermal printers let
the host suspend them and then fail to wake, which presents as a queue that
accepts a job and never prints it. `99-labelprinter.rules` disables autosuspend
for printer-class USB devices.

**A single bad job looks like a dead printer.** A filter exiting non-zero
disables the whole queue. `cupsenable labels` brings it back;
`journalctl -u cups -n 50` says why it failed.

**The Pi never comes back after a power event.** All the app services
(`labelserver`, `cups`, `avahi-daemon`, `wifi-powersave-off`) are `enable
--now`'d, so a clean boot restarts everything on its own — but that assumes
the boot itself succeeds. An unclean shutdown (a power outage) is exactly
when a Pi 2's SD card is likely to corrupt its filesystem and stall on an
fsck, and there's nobody there to power-cycle it. `install.sh` enables the
Pi's hardware watchdog (`dtparam=watchdog=on` plus a
`/etc/systemd/system.conf.d/watchdog.conf` drop-in) so systemd reboots the
board if it ever stops petting the watchdog — a hung boot self-heals instead
of sitting dark. This needs a reboot after install to take effect, since
`dtparam` is read at boot time. It doesn't fix corruption on the SD card
itself; if repeated reboots don't bring it back, pull the card and run
`fsck` on another machine, or reflash.

`install.sh` also switches the journal to persistent storage
(`/etc/systemd/journald.conf.d/persistent.conf`, capped at 200M). Without
that, journald keeps logs in tmpfs and a watchdog reboot erases the very
history that would explain the hang. After one fires, `journalctl -b -1 -e`
shows the previous boot's tail — often the last thing that happened before
things went quiet.

## Decisions

Newest first. Don't delete entries. When a decision is replaced, mark it superseded.

### 2026-12-11 — Commands that need sudo on the Pi are handed over in a form that works

- **Context:** The command given to apply the headless-boot change, `ssh ... 'git pull && sudo ./scripts/install.sh && sudo reboot'`, stopped at the first `sudo` with "a terminal is required to read the password". It had been handed over without checking that it could run non-interactively.
- **Decision:** A command that needs `sudo` on the Pi uses pattern A (a local prompt piped to `sudo -S`, recommended) or pattern B (`ssh -t`), both documented under "Running commands on the Pi over ssh", with the host and path filled in. The pattern-A mechanics were tested in zsh and bash against stubbed `ssh`, `sudo`, `git` and `reboot`, including a wrong password stopping before the reboot.
- **Why:** The failure is silent about its cause until you read the last line, and the `&&` chain left the Pi half-updated. A pattern that prompts for the password itself needs no terminal on the remote side, and the password stays out of arguments and shell history.
- **Alternatives considered:** Passwordless sudo for `install.sh` or for everything, which gives a compromised LAN machine root on the Pi. Putting the password in the command line, which leaves it in shell history and the process list.
- **Status:** active

### 2026-12-11 — Boot headless and measure availability; power and Ethernet deferred

- **Context:** The Pi went unresponsive again on 2026-12-10, and the goal is more than 95% availability. Nothing measured availability. Its logs gave a baseline (see Gotchas): 96.7% over 60 days, about 4 outages a day, which reads as unreliable because each lands at a random moment and lasts 9 to 17 minutes. The Pi turned out to be on the desktop image (`lightdm`, PackageKit, colord, udisks2 all running; PackageKit spent 38 seconds refreshing its package cache during the outage), not the Lite image this skill described.
- **Decision:** `install.sh` sets the boot target to `multi-user.target` through `scripts/headless-boot.sh` (next boot only, `HEADLESS=0` to keep the desktop), and installs `network-availability` so the goal is a number you can read. The skill, README and TD-2 now describe the Pi as it is (Trixie, Python 3.13.5).
- **Why:** The desktop session is load a print server never uses, on a board whose supply is already sagging, and it's one switch rather than masking services one at a time (the session starts them over D-Bus). Booting without it is safe for wifi on this Pi: the connection's secret is system-stored (`psk-flags=0`, all users, autoconnect on, checked 2026-12-11), so nothing in a desktop session is needed to reconnect. With an agent-owned secret it would not be, so check that before running this on another Pi.
- **Not done, on purpose:** Replacing the supply and cable and plugging in Ethernet, which Mike will try later and which are the likely real fix (TD-6). Tightening the watchdog's timings (TD-7), because wired makes them moot and they can't be tested against the real failure from here.
- **Alternatives considered:** Masking PackageKit and the others individually. Measuring from another machine, which needs an always-on one on the LAN. Reporting the watchdog's own uptime ratio without the worst case, which hides that every outage starts before its first failed check.
- **Status:** active

### 2026-10-05 — Keep the Pi on Python 3.11 (Bookworm) for now, and lock for CI only

- **Context:** The standards audit (ENG-03, ENG-04, ENG-07) found no Python pin and no lockfile. Raspberry Pi OS Bookworm ships Python 3.11.2 and is now listed as Legacy, with Trixie (Python 3.13.5) available as a 32-bit Lite image. Python 3.11 gets security fixes until 2027-10 (devguide.python.org/versions, checked 2026-10-05). numpy 2.5 requires Python 3.12 or newer, so a 3.11 lock resolves numpy 2.4.
- **Decision:** `.python-version` pins 3.11, `pyproject.toml` has `requires-python = ">=3.11"` and a `uv.lock`, and CI installs from the lock on that Python. `requirements.txt` remains what `install.sh` installs on the Pi. Moving to Trixie is logged as TD-2, not done here.
- **Correction (2026-12-11):** The premise was wrong for the deployed Pi. It already runs Trixie with Python 3.13.5, so CI's 3.11 is not the interpreter the Pi runs. The pin stands until TD-2 is decided.
- **Why:** CI should run the interpreter the Pi runs. A runtime upgrade would also need testing on the real Pi 2, which can't be done from CI.
- **Alternatives considered:** Pinning 3.14 (the latest stable) to match a development machine, which tests a different interpreter than production. Locking `requirements.txt` with hashes, which would fight apt's numpy and Pillow.
- **Status:** active

### 2026-09-14 — Order avahi after the network and drop IPv6 mDNS

- **Context:** The Pi renamed itself `label-printer-server-2` after reboots, because avahi started probing while `wlan0` was still associating (commit bf570ac).
- **Decision:** `avahi-hostname-stability.conf` orders avahi after `network-online.target` and kills a wedged process first, and `use-ipv6` is off in `avahi-daemon.conf`.
- **Why:** Avahi ships with no ordering against the network and loses the race against a cached record. IPv6 privacy-address churn happened in the same window, and the box is only discovered over IPv4 on the LAN.
- **Alternatives considered:** > TODO(history): not recorded.
- **Status:** active

### 2026-08-29 — Watchdogs and a persistent journal

- **Context:** A cold boot left the wifi dongle off the network (commit 6033280), a power event could stall a boot on fsck with nobody to power-cycle the Pi (29ce906), and journald in tmpfs erased the history that would explain a hang (9b54246).
- **Decision:** A network watchdog pings the gateway and escalates to a restart and then a reboot, logging each step and a diagnostic snapshot to `/var/log/network-watchdog.log`. The hardware watchdog is enabled (`dtparam=watchdog=on` and a systemd drop-in), and the journal is persistent, capped at 200M.
- **Why:** A background process failing silently at 2 AM is worse than a slower failure with a log line explaining why.
- **Alternatives considered:** > TODO(history): not recorded.
- **Status:** active

### 2026-08-09 — Reuse apt's numpy and Pillow through `--system-site-packages`

- **Context:** Compiling numpy and Pillow from source on a Pi 2 takes a very long time (commit 1ea7c5f).
- **Decision:** The venv is created with `--system-site-packages`. `pypdfium2` was chosen partly because it publishes `manylinux_2_17_armv7l`. The CUPS filter uses the system Python, so `python3-numpy` is an apt dependency and `install.sh` verifies `import numpy`.
- **Why:** Nothing needs compiling on the Pi.
- **Alternatives considered:** Building from source, or a different PDF library without an armv7 wheel.
- **Status:** active

### 2026-08-09 — Turn off wifi power saving and USB autosuspend

- **Context:** USB wifi dongles sleep and only wake when the Pi sends traffic, and cheap thermal printers let the host suspend them and fail to wake (commit 1ea7c5f).
- **Decision:** `wifi-powersave-off.service` disables power saving on every `wl*` interface at boot, and `99-labelprinter.rules` disables autosuspend for printer-class USB devices.
- **Why:** Without them the Pi looks dead from other devices, or a queue accepts a job and never prints it.
- **Alternatives considered:** > TODO(history): not recorded.
- **Status:** active

## Trade-offs

A Pi 2 on wifi with a USB printer is cheap and fits the house, and the price is
a pile of defensive wiring (watchdogs, power-save and autosuspend overrides)
for hardware that fails quietly. We accept a CI whose Python (3.11) isn't the
Pi's (3.13.5) and that tests the lockfile's versions rather than the Pi's apt
ones (TD-2, TD-3). The wifi dongle's under-voltage drops (the 2026-10-04 and
2026-12-10 outages) now point at moving to Ethernet and replacing the power
supply; until then the watchdogs only shorten each outage (TD-6).

## Related

- `cups-print-chain`: what `install.sh` places, and the stuck-job commands.
- `tspl-printer-protocol`: `scripts/testprint.sh --raw` bypasses CUPS to test the printer.
- `mail-intake`: the data directory, `mail.env`, and why the unit uses `ProtectSystem=full`.
- `label-web-app`: why the service runs one gunicorn worker.
- TECH-DEBT.md: TD-2 (CI's Python versus the Pi's), TD-3 (CI versus the Pi's apt versions), TD-6 to TD-8 (the outages, slow recovery, network-only measurement).
