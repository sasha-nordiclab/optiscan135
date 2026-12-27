"""Writes THIRD-PARTY-NOTICES.txt for the desktop application: the licence of OptiScan and of everything the build puts
into the application beside it (Python, the Python packages, libusb, the models), with their full texts.

    python packaging/notices.py OUT.txt     (run with the Python the application is built with)

The packages' texts are read from their own installed metadata, so the file follows the versions of the build.
packaging/macos/build.sh and packaging/build.py run it and put the file into the application.
"""
from __future__ import annotations

import importlib.metadata as metadata
import ssl
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / "packaging" / "licenses"

# The Python distributions that end up inside the application (PyInstaller's analysis of the build), with the licence
# of each as its authors give it; the window's toolkit differs by system. The build tools (pyinstaller, altgraph,
# macholib, pip) are not shipped. A distribution that is not installed is left out.
SHIPPED = ["pyusb", "numpy", "pillow", "onnxruntime", "pywebview", "bottle", "proxy_tools", "packaging",
           "importlib_resources", "typing_extensions", "setuptools"]
if sys.platform == "darwin":
    SHIPPED += ["pyobjc-core", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz", "pyobjc-framework-WebKit",
                "pyobjc-framework-Security", "pyobjc-framework-UniformTypeIdentifiers"]
elif sys.platform == "win32":
    SHIPPED += ["onnxruntime-directml", "pythonnet", "clr_loader", "cffi", "pycparser"]
else:
    SHIPPED += ["QtPy", "PySide6_Essentials", "PySide6_Addons", "shiboken6"]

# Distributions that ship no licence file: the licence named by their metadata, written out.
MIT = """Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit
persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the
Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE
WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE."""

LINE = "=" * 100


def section(title: str, body: str) -> str:
    return f"{LINE}\n{title}\n{LINE}\n\n{body.strip()}\n\n"


def package(name: str) -> str:
    try:
        dist = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return ""
    meta = dist.metadata
    classified = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    licence = (meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0] or ", ".join(classified)
               or "see below").strip()
    home = meta.get("Home-page") or next((u.split(",", 1)[1].strip() for u in meta.get_all("Project-URL") or []), "")
    head = f"{meta['Name']} {dist.version}\nLicence: {licence}\n{home}".strip()
    texts = []
    for f in dist.files or []:
        if any(k in f.name.upper() for k in ("LICEN", "COPYING", "NOTICE")) and not str(f).endswith(".py"):
            try:
                texts.append(f"--- {f}\n\n{Path(dist.locate_file(f)).read_text(encoding='utf-8', errors='replace').strip()}")
            except OSError:
                continue
    if not texts:  # pyobjc-core, proxy_tools: MIT by their metadata, no file in the wheel
        author = meta.get("Author") or meta.get("Author-email") or meta["Name"]
        texts.append(f"Copyright (c) {author}\n\n{MIT}")
    return section(head, "\n\n".join(texts))


def python_licence() -> str:
    """Python's LICENSE.txt: in lib/pythonX.Y on macOS and Linux, at the top of the installation on Windows."""
    base = Path(sys.base_prefix)
    for path in (base / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt", base / "LICENSE.txt"):
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return "PSF License Agreement for Python: https://docs.python.org/3/license.html"


def main(out: Path) -> None:
    parts = [
        "OptiScan 135: licences\n\n"
        "NordicLab OptiScan 135 is free software under the MIT licence (first section). The application also contains\n"
        "the software and models listed after it, each under its own licence, given here in full.\n"
        "Plustek and OpticFilm are trademarks of Plustek Inc.; OptiScan is not affiliated with Plustek.\n\n",
        section("NordicLab OptiScan 135\nLicence: MIT\nhttps://github.com/sasha-nordiclab/optiscan135",
                (ROOT / "LICENSE").read_text(encoding="utf-8")),
        section(f"Python {sys.version.split()[0]}\nLicence: PSF-2.0 (with the licences of the parts it contains)\nhttps://www.python.org",
                python_licence()),
        section("libusb 1.0.30 (the build of libusb-package 1.0.30.1)\nLicence: LGPL-2.1-or-later\nhttps://libusb.info\n"
                "Source: https://github.com/libusb/libusb/releases/tag/v1.0.30",
                "libusb is linked dynamically: it is a separate file inside the application (libusb-1.0.dylib, .so or\n"
                ".dll) and may be replaced by another build of libusb 1.0. Its source code is at the address above.\n\n"
                + (TEXTS / "libusb-LGPL-2.1.txt").read_text(encoding="utf-8")),
        section(f"{ssl.OPENSSL_VERSION} (inside Python, for the look for a new release over HTTPS)\nLicence: Apache-2.0\n"
                "https://www.openssl.org", (TEXTS / "Apache-2.0.txt").read_text(encoding="utf-8")),
        section("LaMa inpainting model (big-lama), ONNX port Carve/LaMa-ONNX, file models/lama_lean.onnx\n"
                "Licence: Apache-2.0\nhttps://github.com/advimman/lama\nhttps://huggingface.co/Carve/LaMa-ONNX\n"
                "Used to repair the places marked as dust. Changed by packaging/lean_lama.py of OptiScan: its Fourier transforms\n"
                "are written as matrix products and the batch is fixed to one; the weights are the original's.",
                (TEXTS / "Apache-2.0.txt").read_text(encoding="utf-8")),
        section("Deep image orientation detection, file models/orientation_model_v2_0.9882.onnx\nLicence: MIT\n"
                "https://github.com/duartebarbosadev/deep-image-orientation-detection\n"
                "https://huggingface.co/DuarteBarbosa/deep-image-orientation-detection\nUsed unchanged, to turn frames upright.",
                (TEXTS / "orientation-model-MIT.txt").read_text(encoding="utf-8")),
        section("sp500-native\nLicence: MIT\nhttps://github.com/Toni-Chan/sp500-native\n"
                "OptiScan's driver for the Fujifilm Frontier SP-500 (optiscan/sp500) and\nthe picture from its shots (optiscan/picture/honeycomb.py) are a port of its code to Python.",
                (TEXTS / "sp500-native-MIT.txt").read_text(encoding="utf-8")),
        section("PyInstaller bootloader\nLicence: GPL-2.0-or-later with the PyInstaller bootloader exception\nhttps://pyinstaller.org",
                "The application is started by PyInstaller's bootloader. Its licence allows it to be distributed with\n"
                "programs under any licence: \"In addition to the permissions in the GNU General Public License, the authors\n"
                "give you unlimited permission to link or embed compiled bootloader and related files into combinations\n"
                "with other programs, and to distribute those combinations without any restriction coming from the use of\n"
                "those files.\" Source: https://github.com/pyinstaller/pyinstaller"),
    ]
    if sys.platform not in ("darwin", "win32"):
        parts.append(section("Qt 6 (inside PySide6), the window's toolkit on Linux\nLicence: LGPL-3.0-only\nhttps://www.qt.io\n"
                             "Source: https://download.qt.io/official_releases/qt/",
                             "Qt and PySide6 are linked dynamically: they are separate libraries inside the application and may be\n"
                             "replaced by other builds of the same version. Their licence texts follow in the sections of PySide6."))
    if sys.platform == "win32":
        parts.append(section("DirectML (DirectML.dll, inside onnxruntime-directml), on Windows\nLicence: Microsoft Software License Terms, "
                             "Microsoft DirectX Machine Learning (DirectML)\nhttps://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License",
                             "Used unchanged, for the dust repair on the graphics chip. It is not open source; its terms, at the address above,\n"
                             "allow it to be distributed inside an application."))
    parts += [package(name) for name in SHIPPED]
    out.write_text("".join(parts), encoding="utf-8")
    print(f"notices: {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
