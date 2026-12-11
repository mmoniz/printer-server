# Tech debt

This file lists shortcuts we took on purpose, problems we know about, and fixes we put off. Log them here instead of leaving TODOs in code, so they stay visible and can be prioritized.

**Adding an entry:** give it the next ID and fill in every column. **Impact** says what goes wrong, or what gets harder, if we leave it. **Area** is the skill or component it belongs to.

**Paying one off:** move the row to **Resolved** and add the PR link.

## Open

| ID | Area | Issue | Impact | Proposed fix | Logged |
|---|---|---|---|---|---|
| TD-1 | repo-standards | CI runs `ruff check` but no format check or typecheck (ENG-06). `ruff format` would reformat 19 files (about 1,000 changed lines), and mypy reports 10 errors in `mail.py`, `mailstore.py` and `normalize.py`. | A formatting or typing regression merges unnoticed. Folding the reformat into the standards PR would have buried the real changes. | A follow-up `refactor/` PR: format the repo, fix the 10 mypy errors, and add both steps to CI. | 2026-10-05 |
| TD-2 | pi-deployment | The Pi already runs Raspberry Pi OS Trixie (Debian 13) with Python 3.13.5 (checked over ssh, 2026-12-10), but `.python-version`, `requires-python` and CI use 3.11, on the premise that the Pi runs Bookworm's 3.11. | CI tests an interpreter the Pi doesn't run. A change in 3.13 behavior, or an apt numpy built for 3.13, would show up on the Pi first. | Decide whether CI and the pins move to 3.13 (check that apt's numpy and Pillow on Trixie armv7 and `uv.lock` resolve), then change `.python-version`, `requires-python` and CI together in a `chore/` PR. | 2026-10-05 |
| TD-3 | pi-deployment | `requirements.txt` keeps `>=` floors so the Pi can reuse apt's numpy and Pillow, while CI tests the versions in `uv.lock`. | The Pi can run versions CI never tested. | Test the apt versions in CI (a Trixie container with `python3-numpy`, `python3-pil`), or add constraints for the Pi install. | 2026-10-05 |
| TD-4 | label-web-app | `labelserver/app.py` ends with `app.run(host="0.0.0.0", port=8080, debug=True)` behind `if __name__ == "__main__"`. | Running `python labelserver/app.py` exposes Flask's interactive debugger to the whole LAN. Nothing in the repo does this (the service uses gunicorn, the docs use `flask run`), but nothing prevents it either. | Bind to `127.0.0.1` and drop `debug=True`, with a test that reads the entry point. | 2026-10-05 |
| TD-5 | tests | `pytest -W default` shows `ResourceWarning`s: sockets left open in two `test_urlfetch.py` tests, and a sqlite connection left open. | Noise now. These could hide a real leak later. | Close the sockets and connections in the fixtures. | 2026-10-05 |
| TD-6 | pi-deployment | The Pi drops off the network about 4 times a day (240 outages in the 60 days to 2026-12-10, 101 ending in a watchdog reboot). The evidence points at power and the wifi dongle: `vcgencmd get_throttled` was `0x50005` five minutes after a boot, one 5.5 hour boot logged 602 under-voltage events, and the dongle hops among three mesh access points. `eth0` is unplugged. | Network availability is 96.3% over the last 7 days (95.5% worst case), 0.5 point over the 95% goal, and each outage lasts 9 to 17 minutes at a random time. | Run Ethernet to the Pi and replace the power supply and cable, then check `network-availability --days 7` and `vcgencmd get_throttled` (want `0x0`). Mike is exploring both. | 2026-12-11 |
| TD-7 | pi-deployment | The network watchdog takes a median 9 minutes to recover a wifi drop, and 17 when it reboots: it checks every 3 minutes, restarts networking at the third failure and reboots at the sixth. | Every wifi drop costs minutes even when a restart would fix it. | Once Ethernet is settled, check every minute, restart networking at the first or second failure, and reset the USB dongle before rebooting. Wired may make this moot, so hold until then. | 2026-12-11 |
| TD-8 | pi-deployment | `network-availability` measures the network layer only. It can't see CUPS or the web app being down while the network is up, or a hang that stops the watchdog too. | The 95% goal could be met on paper while labels don't print. | Have the watchdog also probe `/healthz` and log its failures in the same format. | 2026-12-11 |

## Resolved

| ID | Area | Issue | Resolution | Resolved |
|---|---|---|---|---|
