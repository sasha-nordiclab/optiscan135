# Packaging

The film editor is built into a desktop application with PyInstaller: `optiscan_app.py` starts the editor's server on a
local port and shows it in a window of its own (pywebview). macOS has a script of its own; Linux and Windows share one.
The Linux and Windows builds have not been tried with a scanner: [docs/linux-windows.md](../docs/linux-windows.md).

Build output goes to `local/appbuild/`, which is not in git.

## macOS

```bash
python3 -m venv local/appbuild/venv
local/appbuild/venv/bin/pip install numpy Pillow pyusb pyinstaller pywebview onnxruntime libusb-package onnx
(cd packaging && ../local/appbuild/venv/bin/python -c "import build; build.fetch_models()")   # into local/models/
local/appbuild/venv/bin/python packaging/lean_lama.py
zsh packaging/macos/build.sh
```

The result is `local/appbuild/dist/OptiScan 135.app`, for Apple silicon, signed ad hoc. The script stops without
onnxruntime or without the models in `local/models/`: `orientation_model_*.onnx` for turning frames upright, and
`lama_lean.onnx` for the dust repair, which `lean_lama.py` makes from the downloaded `lama_fp32.onnx`.

`ARCH=x86_64` builds for Intel Macs into `local/appbuild/dist-x86_64`, under Rosetta, with a second environment. The
commands for it are in the comment at the top of `macos/build.sh`.

## Linux and Windows

```bash
python packaging/build.py --fetch-models --smoke
```

The result is a folder `local/appbuild/dist/OptiScan 135` and its archive (`.tar.gz` on Linux, `.zip` on Windows).
`--fetch-models` downloads the models and checks their sha256. Without models the application has no dust repair and no
turning upright. `--smoke` starts the built program without a window and fails if it does not answer. On macOS the
script refuses to run. The Python packages, and the system libraries Linux needs, are listed in
`.github/workflows/release.yml`.

That workflow runs this on GitHub for Linux and Windows when a release with a `v` tag is published, or by hand. It keeps
the archives as artifacts and attaches them to the release (by hand: only when a tag is given).

## A release of the Mac application

```bash
zsh packaging/macos/release.sh
```

It takes the version from `optiscan/__init__.py` and stops if `CHANGELOG.md` has no section for it. Then it builds the
application, runs the self-check if `OPTISCAN_SELFTEST` is set, and packs a disk image with a link to Applications. For
Apple silicon it also writes the Homebrew cask with the image's checksum and the release notes. It publishes nothing: it
prints the commands that do. With `ARCH=x86_64` it makes the Intel image only. The cask:
[homebrew/README.md](homebrew/README.md).

## The self-check

`OPTISCAN_SELFTEST=<scan name>` makes the application open that scan (or the newest), run the page's shader check,
print a line starting with `SELFTEST` and quit:

```bash
OPTISCAN_SELFTEST=<scan name> "local/appbuild/dist/OptiScan 135.app/Contents/MacOS/OptiScan 135"
```

`OPTISCAN_SMOKE=1` is the smaller check for a machine with no screen: it starts the server, asks it for the page and the
list of scans, prints `SMOKE ok` and quits.

`macos/release.sh` prints that line and goes on whatever it says, so read it: there must be no `error`, and `off`, the
number of points that differ by more than 1, should be 0.

## Variables

| Variable | Read by | Meaning |
|---|---|---|
| `ARCH` | `macos/build.sh`, `macos/release.sh` | `arm64` (default) or `x86_64` |
| `PYTHON` | `macos/build.sh` | the Python to build with, instead of the one in `local/appbuild/venv` |
| `LIBUSB` | `macos/build.sh` | the libusb library to put into the application, instead of `libusb-package`'s or Homebrew's |
| `TRIAL` | `macos/build.sh`, `build.py` | a trial build: the steps it may send to a scanner the driver is not proven on |
| `OPTISCAN_SELFTEST` | the application, `macos/release.sh` | see above |
| `OPTISCAN_SMOKE` | the application | see above |
| `OPTISCAN_SCANS` | the application | the folder of the scans, over the one chosen in Settings (default `~/OptiScan`) |

A trial build lies beside the usual one, in `dist-trial` (for Intel: `dist-x86_64-trial`). It is made for owners of such
a scanner, on the author's word only; no workflow makes one. The names of the steps are `STEPS` in
`optiscan/plustek/models.py`; how they are allowed: [docs/driver.md](../docs/driver.md).

## Files

| File | What it is |
|---|---|
| `optiscan_app.py` | The application: the editor's server in a window, its menus, closing while the scanner works, the self-check |
| `build.py` | Builds and packs the Linux and Windows application |
| `macos/build.sh` | Builds the Mac application |
| `macos/release.sh` | Builds the disk image, cask and notes of a Mac release |
| `macos/OptiScan.icns` | The Mac icon |
| `notices.py` | Writes `THIRD-PARTY-NOTICES.txt`, the licences of everything the application carries; every build runs it |
| `lean_lama.py` | Rewrites the dust repair model so that it runs quicker, with the same weights |
| `licenses/` | Licence texts that `notices.py` puts into that file |
| `icons/` | `optiscan.ico` for Windows, `optiscan.png` for Linux |
| `linux/install.sh` | Installs the Linux application for the current user and the udev rule; `--uninstall` leaves the rule and says how to remove it |
| `linux/60-optiscan.rules` | The udev rule that lets the person at the computer use the scanner without root |
| `linux/optiscan-135.desktop` | The entry in the application menu |
| `linux/README.txt`, `windows/README.txt` | The instructions packed into the Linux and Windows archives |
| `homebrew/optiscan-135.rb` | The cask template, see [homebrew/README.md](homebrew/README.md) |

The Scanner Tester is built by scripts of its own in [`tools/tester/`](../tools/tester/README.md).
