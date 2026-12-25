#!/bin/zsh
# Builds "OptiScan 135.app" into local/appbuild/dist with PyInstaller, for Apple silicon; ARCH=x86_64 builds it for Intel
# Macs into local/appbuild/dist-x86_64, run under Rosetta with an environment of its own:
#   arch -x86_64 /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 -m venv local/appbuild/venv-x86_64
#   arch -x86_64 local/appbuild/venv-x86_64/bin/python -m pip install numpy Pillow pyusb pyinstaller pywebview "onnxruntime==1.23.2" libusb-package
# (1.23.2 is the last onnxruntime made for Intel Macs; it needs macOS 13.)
# Needs a Python environment with numpy, Pillow, pyusb, pyinstaller, pywebview, onnxruntime and libusb-package:
#   python3 -m venv local/appbuild/venv
#   local/appbuild/venv/bin/pip install numpy Pillow pyusb pyinstaller pywebview onnxruntime libusb-package
# libusb's dylib is copied into the application (see LIBUSB below) and the models in local/models (the dust repair
# lama_lean.onnx, made from lama_fp32.onnx by tools/lean_lama.py, the turn upright orientation_model_*.onnx): without them, or
# without onnxruntime, the application has no dust repair and no turning upright.
set -e
cd "${0:A:h}/../.."
ARCH=${ARCH:-arm64}
if [[ $ARCH == x86_64 ]]; then
  PY=(arch -x86_64 ${PYTHON:-local/appbuild/venv-x86_64/bin/python}); OUT=local/appbuild/dist-x86_64; WORK=local/appbuild/work-x86_64
  # The tools of Xcode's toolchain behind /usr/bin (lipo, otool, install_name_tool, strip) are arm64 only here
  # (`lipo -archs "$(xcrun -f lipo)"`): PyInstaller under Rosetta reaches them, and codesign, through these
  TOOLS=local/appbuild/tools-arm64; mkdir -p $TOOLS
  for t in lipo codesign otool install_name_tool strip; do
    print -r -- "#!/bin/sh
exec arch -arm64 /usr/bin/$t \"\$@\"" > $TOOLS/$t; chmod +x $TOOLS/$t
  done
  export PATH="$PWD/$TOOLS:$PATH"
else
  PY=(${PYTHON:-local/appbuild/venv/bin/python}); OUT=local/appbuild/dist; WORK=local/appbuild/work
fi
# A trial build for owners of a scanner the driver is not proven on (optiscan/models.py: PROVEN): TRIAL names the steps it
# may send to such a scanner, as OPTISCAN_TRIAL does for a run (TRIAL=start,load,scan,quit). It is built beside the
# usual one, into <dist>-trial. Only on the author's word, for a build that goes to an owner.
EXTRA=()
if [[ -n $TRIAL ]]; then
  OUT=$OUT-trial; WORK=$WORK-trial
  mkdir -p local/appbuild
  print -r -- "$TRIAL" > local/appbuild/trial.txt
  EXTRA=(--add-data "$PWD/local/appbuild/trial.txt:.")
  echo "trial build: steps $TRIAL"
fi
# libusb: the one of the Python package libusb-package when it is installed (built for macOS 11 and newer, so the
# application runs on other Macs), else Homebrew's (built for this Mac's macOS and newer only). Homebrew's is of this
# Mac's own kind (arm64 on Apple silicon), so the Intel build never takes it: a library of the wrong kind would go into
# the application without a word and the scanner would not be found on an Intel Mac. LIBUSB=<path> names one by hand.
if [[ -z $LIBUSB ]]; then
  LIBUSB=$($PY -c "import libusb_package; print(libusb_package.get_library_path())" 2>/dev/null) || LIBUSB=
  if [[ -z $LIBUSB && $ARCH == x86_64 ]]; then
    echo "libusb for Intel is missing: the Python environment of the Intel build has no libusb-package." >&2
    echo "  $PY -m pip install libusb-package" >&2
    echo "  (or LIBUSB=<an x86_64 libusb-1.0.dylib>; Homebrew's libusb on this Mac is not taken for the Intel build)" >&2
    exit 1
  fi
  [[ -n $LIBUSB ]] || LIBUSB="$(brew --prefix libusb)/lib/libusb-1.0.dylib"
fi
[[ -f $LIBUSB ]] || { echo "libusb is missing: no file $LIBUSB" >&2; exit 1; }
LIBUSB_ARCHS=$(/usr/bin/lipo -archs "$LIBUSB")
[[ " $LIBUSB_ARCHS " == *" $ARCH "* ]] || { echo "libusb is of the wrong kind: $LIBUSB is built for $LIBUSB_ARCHS, the application for $ARCH" >&2; exit 1; }
echo "libusb: $LIBUSB"
VERSION=$($PY -c "import optiscan; print(optiscan.__version__)")
$PY -c "import onnxruntime" || { echo "onnxruntime is missing: $PY -m pip install onnxruntime"; exit 1; }
ls local/models/lama_lean.onnx local/models/orientation_model_*.onnx >/dev/null
# the licences of everything the application carries (Help > Open Source Licences)
mkdir -p local/appbuild
$PY packaging/notices.py local/appbuild/THIRD-PARTY-NOTICES.txt
# the commit it is built from, "+" after it when files were changed since, for the logs and reports of the program (optiscan/runlog.py)
git describe --always --exclude '*' --abbrev=7 --dirty=+ > local/appbuild/commit.txt 2>/dev/null || true
$PY -m PyInstaller --noconfirm --clean --windowed \
  --name "OptiScan 135" \
  --icon "$PWD/packaging/macos/OptiScan.icns" \
  --osx-bundle-identifier com.nordiclab.optiscan135 \
  --paths "$PWD" --paths "$PWD/app" --paths "$PWD/tools" \
  --hidden-import merge --hidden-import backtest \
  --add-data "$PWD/app/static:static" \
  --add-binary "$LIBUSB:." \
  $(for m in local/models/lama_lean.onnx local/models/orientation_model_*.onnx; do print -r -- --add-data "$PWD/$m:models"; done) \
  --hidden-import onnxruntime --collect-binaries onnxruntime \
  --collect-submodules optiscan \
  --exclude-module tkinter --exclude-module curses --exclude-module _curses \
  --add-data "$PWD/local/appbuild/THIRD-PARTY-NOTICES.txt:." --add-data "$PWD/local/appbuild/commit.txt:." "${EXTRA[@]}" \
  --distpath $OUT --workpath $WORK --specpath $WORK \
  packaging/optiscan_app.py
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$OUT/OptiScan 135.app/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :NSHumanReadableCopyright string 'NordicLab OptiScan 135, MIT licence. Not affiliated with Plustek.'" "$OUT/OptiScan 135.app/Contents/Info.plist"
codesign --force --deep --sign - "$OUT/OptiScan 135.app"  # the Info.plist changed after PyInstaller signed it
echo "built: $OUT/OptiScan 135.app ($ARCH)"
