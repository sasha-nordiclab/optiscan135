# OptiScan 135 on Linux and Windows (experimental)

## State

The Linux and Windows builds are made automatically on GitHub and they
start, but nobody has run a scanner with them yet: the author only has a
Mac. From the sources, with changes of their own, one owner has scanned with
an OpticFilm 135i on Windows 11 (2026-12-23, issue 26); another has run the
driver's scans on an 8200i SE on Windows (2026-12-20, issue 16). If you own an OpticFilm 135 and try one, please report how it went,
good or bad, at https://github.com/sasha-nordiclab/optiscan135/issues

## Linux

**You need:** a 64-bit PC (x86_64) and a recent desktop distribution with
glibc 2.35 or newer, for example Ubuntu 22.04+ or Fedora 38+.

**Install:** unpack the archive, open a terminal in the `OptiScan 135`
folder and run:

```
./install.sh
```

It copies the program to `~/.local/opt/optiscan-135`, adds it to your
application menu and asks for your password once. Use `./install.sh --no-udev`
to skip that step. Start it from the menu, or with `./"OptiScan 135"`.

**Why the password?** Linux normally lets only root use a USB scanner. The
installer adds a small rule (`60-optiscan.rules`) to `/etc/udev/rules.d/`
so that you, the person at the computer, can use it. It names the 135, the
135i, the 8200i and the 8300i (USB IDs 07b3:1422, 1436, 1825, 181f). Unplug
and replug the scanner afterwards.

**Where things are**

- Scans: `~/OptiScan` (up to 0.2.1 `~/Documents/OptiScan`)
- Settings: `~/.config/optiscan-135`
- Log: `~/.local/state/optiscan-135/logs`

**Uninstall:** `./install.sh --uninstall`. Scans and settings stay. To remove
the rule: `sudo rm /etc/udev/rules.d/60-optiscan.rules` and
`sudo udevadm control --reload-rules`.

### From the sources, on Linux

Nobody has reported a scan this way yet. On Debian or Ubuntu, from the root of the repository:

```
sudo apt install libusb-1.0-0 python3-venv
python3 -m venv .venv && .venv/bin/pip install -e ".[editor,picture]"
sudo cp packaging/linux/60-optiscan.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

Python has to be 3.11 or newer. Unplug and replug the scanner, then ask it where it stands, which changes nothing:
`.venv/bin/python -m optiscan status`. How to go on: [driver.md](driver.md#a-session).

## Windows

**You need:** Windows 10 or 11, 64-bit.

**The important step: switch the scanner's driver.** Windows gives the
scanner to Plustek's own driver. OptiScan uses libusb, which needs the
WinUSB driver. The free tool [Zadig](https://zadig.akeo.ie) does the switch:

1. Plug in the scanner and switch it on.
2. Open Zadig and choose Options > List All Devices.
3. Pick the device with USB ID `07B3 1422` (its name may be "OpticFilm 135"
   or "Film Scanner"). For another scanner: `07B3 1436` is the 135i,
   `07B3 1825` the 8200i, `07B3 181F` the 8300i.
4. Make sure the target driver is WinUSB.
5. Press Replace Driver.

**Warning:** afterwards QuickScan Plus and other Plustek software will not
see the scanner. To get them back, open Device Manager, right-click the
device, choose Uninstall device with "Delete the driver software for this
device" ticked, then reconnect the scanner or reinstall Plustek's software.

**Run it:** unzip anywhere and start `OptiScan 135.exe`. It needs the
Microsoft Edge WebView2 Runtime (built into Windows 11 and current
Windows 10; otherwise get it from Microsoft). SmartScreen may warn because
the program is not signed: choose More info, then Run anyway.

**Where things are**

- Scans: `%USERPROFILE%\OptiScan` (up to 0.2.1 `Documents\OptiScan`)
- Settings: `%APPDATA%\OptiScan 135`
- Log: `%LOCALAPPDATA%\OptiScan 135\Logs`

## A build for other scanners (trial)

The usual build scans with the 135, and as an experiment with the 135i, the
8200i and the 8300i: it sends them what has run on an owner's scanner
(`optiscan/plustek/models.py`, `PROVEN`). For an owner who agreed to try a step that
has not run yet, a trial build is made on that system with the names of the
steps it may send:

```
python packaging/build.py --trial 8200i-fine
```

It goes to `local/appbuild/dist-trial`, and its archive has `trial` in its
name; a step nobody knows is refused. GitHub makes none, and none has been
made for Linux or Windows so far. The steps and what each has done on a real
scanner: [plan.md](plan.md), item 3 (135i) and 5.3 (8200i, 8300i). The
[Scanner Tester](../tools/tester/README.md) for Windows records other
programs and has no trials of our driver.

## Licence and support

MIT licence. Licences of the parts we use are in `THIRD-PARTY-NOTICES.txt`.
Support the project: https://ko-fi.com/nordiclab
