# Third-party software and models

OptiScan's own code is under the MIT licence ([LICENSE](LICENSE)). The Mac application also carries the software and
models below. The full texts of all their licences are inside the application (**Help › Open Source Licences**, the
file `THIRD-PARTY-NOTICES.txt`), written at every build by [packaging/notices.py](packaging/notices.py)
from the installed packages and from [packaging/licenses](packaging/licenses).

| What | Licence | Where from |
|---|---|---|
| Python 3.13 | PSF-2.0 | [python.org](https://www.python.org) |
| OpenSSL 3 (inside Python) | Apache-2.0 | [openssl.org](https://www.openssl.org) |
| libusb 1.0.30 | LGPL-2.1-or-later | [libusb.info](https://libusb.info), linked dynamically as `Contents/Frameworks/libusb-1.0.dylib`, replaceable; source at [libusb/libusb](https://github.com/libusb/libusb/releases/tag/v1.0.30) |
| pyusb | BSD-3-Clause | [pyusb](https://github.com/pyusb/pyusb) |
| NumPy | BSD-3-Clause and others | [numpy.org](https://numpy.org) |
| Pillow, with libjpeg, libtiff, libpng, libwebp, FreeType, HarfBuzz, Little CMS and others | MIT-CMU and the libraries' own | [python-pillow](https://github.com/python-pillow/Pillow) |
| ONNX Runtime | MIT | [microsoft/onnxruntime](https://github.com/microsoft/onnxruntime) |
| DirectML 1.15.4 (`DirectML.dll`, Windows only, inside `onnxruntime-directml`) | Microsoft Software License Terms: not open source, may be distributed inside an application | [Microsoft.AI.DirectML](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4/License) |
| pywebview, bottle, proxy_tools | BSD-3-Clause, MIT, MIT | [pywebview](https://github.com/r0x0r/pywebview) |
| PyObjC | MIT | [pyobjc](https://github.com/ronaldoussoren/pyobjc) |
| packaging, importlib_resources, typing_extensions, setuptools | Apache-2.0 or BSD-2-Clause, Apache-2.0, PSF-2.0, MIT | PyPI |
| PyInstaller bootloader | GPL-2.0-or-later with the bootloader exception (allows distribution with any program) | [pyinstaller.org](https://pyinstaller.org) |
| LaMa inpainting model (`lama_fp32.onnx`), for the dust repair, its Fourier transforms rewritten as matrix products by [packaging/lean_lama.py](packaging/lean_lama.py) (`lama_lean.onnx`), the weights unchanged | Apache-2.0 | [advimman/lama](https://github.com/advimman/lama), ONNX port [Carve/LaMa-ONNX](https://huggingface.co/Carve/LaMa-ONNX) |
| sp500-native: `optiscan/sp500`, the driver for the Frontier SP-500, and `optiscan/picture/honeycomb.py`, its picture from the shots, are a port of its code to Python | MIT, © 2026 SP500 Native Contributors | [Toni-Chan/sp500-native](https://github.com/Toni-Chan/sp500-native) |
| Image orientation model (`orientation_model_v2_0.9882.onnx`), used unchanged to turn frames upright | MIT, © 2025 Duarte Barbosa | [duartebarbosadev/deep-image-orientation-detection](https://github.com/duartebarbosadev/deep-image-orientation-detection) |

The models are not in this repository; the build takes them from `local/models` (see
[packaging/macos/build.sh](packaging/macos/build.sh)).

## Names

Plustek and OpticFilm are trademarks of Plustek Inc. Frontier is a trademark of FUJIFILM Corporation, Noritsu of
Noritsu Koki Co., Ltd., Kodak and Kodak Gold of Eastman Kodak Company, Negative Lab Pro of its author. They are named
only to say which scanner this works with and what it is compared with. OptiScan is not affiliated with, endorsed or
supported by any of them.

`captures/` holds logs of the USB traffic between Plustek's QuickScan Plus and the author's scanner, recorded to
learn the protocol; no part of Plustek's software is in this repository or in the application.
