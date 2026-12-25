"""Builds the desktop application on Linux or Windows with PyInstaller, and packs it for a release.

    python packaging/build.py [--fetch-models] [--smoke] [--trial start,load]

The Mac application is built by packaging/macos/build.sh. Here: a folder "OptiScan 135" in local/appbuild/dist with
the program, the page, libusb (from the Python package libusb-package), the licences and the models, packed as
OptiScan-135-<version>-linux-x86_64.tar.gz or OptiScan-135-<version>-windows-x64.zip. --fetch-models downloads the
LaMa and orientation models from Hugging Face into local/models (each checked by its sha256) when they are not there;
without them the application has no dust repair and no turning upright. The LaMa model goes
into the application as tools/lean_lama.py rewrites it (needs onnx). --smoke starts the built program without a
window (OPTISCAN_SMOKE) and fails when it does not answer. Used by .github/workflows/release.yml.

--trial (or TRIAL in the environment, as packaging/macos/build.sh has it) makes a trial build for owners of a scanner
the driver is not proven on (optiscan/models.py: PROVEN): it names the steps the program may send to such a scanner, as
OPTISCAN_TRIAL does for a run. It is built beside the usual one, into dist-trial, and its archive has "trial" in its
name. Only on the author's word, for a build that goes to an owner; no workflow makes one.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "local" / "models"
BUILD = ROOT / "local" / "appbuild"
NAME = "OptiScan 135"
WINDOWS = sys.platform == "win32"

# The models, from where they are published (THIRD_PARTY_NOTICES.md), checked against these checksums.
FETCH = {
    "lama_fp32.onnx": ("https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
                       "1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6"),
    "orientation_model_v2_0.9882.onnx": (
        "https://huggingface.co/DuarteBarbosa/deep-image-orientation-detection/resolve/main/orientation_model_v2_0.9882.onnx",
        "cffe911c1dff47fbfbbd90110aaab9c07134645c460d35b3ae8832079bea91ba"),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch_models() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FETCH.items():
        path = MODELS / name
        if path.is_file() and sha256(path) == digest:
            continue
        print(f"fetching {name}", flush=True)
        part = path.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as reply, open(part, "wb") as out:
            shutil.copyfileobj(reply, out)
        if sha256(part) != digest:
            part.unlink()
            raise SystemExit(f"{name}: the download does not have the published checksum")
        part.replace(path)


def version() -> str:
    sys.path.insert(0, str(ROOT))
    import optiscan

    return optiscan.__version__


def commit() -> str:
    """The commit that is built, "+" after it when files were changed since; "" when git does not say."""
    try:
        return subprocess.run(["git", "describe", "--always", "--exclude", "*", "--abbrev=7", "--dirty=+"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        return ""


def trial_steps(named: str) -> str:
    """The steps of a trial build as they go into trial.txt, "" for a usual build. A name that models.STEPS does not
    have ends the build: the program would leave it out without a word, and the owner would test nothing."""
    sys.path.insert(0, str(ROOT))
    from optiscan import models

    steps = [name.strip() for name in named.split(",") if name.strip()]
    unknown = [name for name in steps if name not in models.STEPS]
    if unknown:
        raise SystemExit(f"--trial: no step is called {', '.join(unknown)}; there are {', '.join(models.STEPS)}")
    return ",".join(steps)


def dist(trial: str = "") -> Path:
    return BUILD / ("dist-trial" if trial else "dist")


def build(trial: str = "") -> Path:
    import libusb_package

    libusb = Path(libusb_package.get_library_path())
    sep = os.pathsep  # PyInstaller's SRC:DEST is SRC;DEST on Windows
    BUILD.mkdir(parents=True, exist_ok=True)
    notices = BUILD / "THIRD-PARTY-NOTICES.txt"
    subprocess.run([sys.executable, str(ROOT / "packaging" / "notices.py"), str(notices)], check=True)
    (BUILD / "commit.txt").write_text(commit() + "\n")  # what the logs and reports of the program say (optiscan/runlog.py)
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
            "--icon", str(ROOT / "packaging" / "icons" / ("optiscan.ico" if WINDOWS else "optiscan.png")),
            "--paths", str(ROOT), "--paths", str(ROOT / "app"), "--paths", str(ROOT / "tools"),
            "--hidden-import", "merge", "--hidden-import", "backtest",
            "--add-data", f"{ROOT / 'app' / 'static'}{sep}static",
            "--add-binary", f"{libusb}{sep}.",
            "--add-data", f"{notices}{sep}.", "--add-data", f"{BUILD / 'commit.txt'}{sep}.",
            "--hidden-import", "onnxruntime", "--collect-binaries", "onnxruntime",
            "--collect-submodules", "optiscan", "--collect-submodules", "webview",
            "--exclude-module", "tkinter", "--exclude-module", "curses", "--exclude-module", "_curses",
            "--distpath", str(dist(trial)), "--workpath", str(BUILD / ("work-trial" if trial else "work")), "--specpath", str(BUILD)]
    if trial:
        (BUILD / "trial.txt").write_text(trial + "\n")  # read by packaging/optiscan_app.py, trial()
        args += ["--add-data", f"{BUILD / 'trial.txt'}{sep}."]
        print(f"trial build: steps {trial}", flush=True)
    if not WINDOWS:
        args += ["--hidden-import", "qtpy", "--collect-submodules", "qtpy"]
    lama = MODELS / "lama_fp32.onnx"
    if lama.is_file() and not (MODELS / "lama_lean.onnx").is_file():
        subprocess.run([sys.executable, str(ROOT / "tools" / "lean_lama.py"), str(lama)], check=True)
    for model in sorted([*MODELS.glob("lama_lean.onnx"), *MODELS.glob("orientation_model_*.onnx")]):
        args += ["--add-data", f"{model}{sep}models"]
    args.append(str(ROOT / "packaging" / "optiscan_app.py"))
    subprocess.run(args, check=True)
    return dist(trial) / NAME


def executable(folder: Path) -> Path:
    return folder / (NAME + ".exe" if WINDOWS else NAME)


def smoke(folder: Path) -> None:
    env = {**os.environ, "OPTISCAN_SMOKE": "1", "OPTISCAN_SCANS": str(BUILD / "smoke-scans")}
    if WINDOWS:  # marked as Windows marks a downloaded archive: the program has to cope with it and load .NET
        for path in list(folder.rglob("*.dll")):
            Path(f"{path}:Zone.Identifier").write_text("[ZoneTransfer]\nZoneId=3\n")
    done = subprocess.run([str(executable(folder))], env=env, capture_output=True, text=True, timeout=120)
    print(done.stdout + done.stderr, flush=True)
    if done.returncode != 0 or "SMOKE ok" not in done.stdout:
        raise SystemExit("the built program did not answer")


def pack(folder: Path, trial: str = "") -> Path:
    v = version() + ("-trial" if trial else "")
    machine = platform.machine().lower().replace("amd64", "x86_64")
    if WINDOWS:
        out = folder.parent / f"OptiScan-135-{v}-windows-x64.zip"
        shutil.copy2(ROOT / "packaging" / "windows" / "README.txt", folder / "README.txt")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(folder.rglob("*")):
                z.write(path, Path(NAME) / path.relative_to(folder))
    else:
        out = folder.parent / f"OptiScan-135-{v}-linux-{machine}.tar.gz"
        for name in ("README.txt", "60-optiscan.rules", "install.sh", "optiscan-135.desktop"):
            shutil.copy2(ROOT / "packaging" / "linux" / name, folder / name)
        shutil.copy2(ROOT / "packaging" / "icons" / "optiscan.png", folder / "optiscan.png")
        with tarfile.open(out, "w:gz") as t:
            t.add(folder, arcname=NAME)
    print(f"packed: {out} ({out.stat().st_size // (1 << 20)} MB)", flush=True)
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fetch-models", action="store_true", help="download the models into local/models when missing")
    parser.add_argument("--smoke", action="store_true", help="start the built program without a window and check it answers")
    parser.add_argument("--trial", metavar="STEPS", default=os.environ.get("TRIAL", ""),
                        help="a trial build: the steps it may send to a scanner the driver is not proven on (default: TRIAL)")
    args = parser.parse_args(argv)
    if sys.platform == "darwin":
        raise SystemExit("On macOS use packaging/macos/build.sh")
    trial = trial_steps(args.trial)
    if args.fetch_models:
        fetch_models()
    folder = build(trial)
    if args.smoke:
        smoke(folder)
    pack(folder, trial)
    return 0


if __name__ == "__main__":
    sys.exit(main())
