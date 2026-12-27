#!/bin/zsh
# Builds "OptiScan Scanner Tester.app" into local/testerbuild/dist and packs it as a zip beside it.
# usage: zsh tools/tester/build.sh      (PYTHON=<python with pyinstaller and pywebview>, default local/appbuild/venv)
# The recorder inside is for both kinds of Mac; the application is for the kind it is built on, or for the one ARCH names
# (ARCH=x86_64 on a Mac with Apple silicon: run under Rosetta in local/appbuild/venv-x86_64, made as packaging/macos/build.sh
# says, because numpy comes for one kind of Mac at a time; the tools of Xcode are reached as that build does).
set -e
ROOT=${0:A:h:h:h}
cd "$ROOT"
B="$ROOT/local/testerbuild"
NAME="OptiScan Scanner Tester"
ARCH=${ARCH:-$(uname -m)}
if [[ $ARCH == x86_64 && $(uname -m) == arm64 ]]; then
  PY=(arch -x86_64 ${PYTHON:-local/appbuild/venv-x86_64/bin/python})
  TOOLS=local/appbuild/tools-arm64; mkdir -p $TOOLS
  for t in lipo codesign otool install_name_tool strip; do
    print -r -- "#!/bin/sh
exec arch -arm64 /usr/bin/$t \"\$@\"" > $TOOLS/$t; chmod +x $TOOLS/$t
  done
  export PATH="$ROOT/$TOOLS:$PATH"
else
  PY=(${PYTHON:-local/appbuild/venv/bin/python})
fi
mkdir -p "$B"
clang -arch x86_64 -arch arm64 -mmacosx-version-min=10.13 -dynamiclib -O1 \
    -o "$B/libusbtrace-universal.dylib" tools/usbtrace/usbtrace.c -framework IOKit -framework CoreFoundation
codesign --force -s - "$B/libusbtrace-universal.dylib"
# libusb for the trials of OptiScan's own driver (tools/tester/drive.py): the one of the Python package libusb-package
LIBUSB=${LIBUSB:-$($PY -c "import libusb_package; print(libusb_package.get_library_path())")}
[[ " $(/usr/bin/lipo -archs "$LIBUSB") " == *" $ARCH "* ]] || { echo "libusb is of the wrong kind for $ARCH: $LIBUSB" >&2; exit 1; }
cp "$LIBUSB" "$B/libusb-1.0.dylib"
$PY packaging/notices.py "$B/THIRD-PARTY-NOTICES.txt"
# the commit it is built from, "+" after it when files were changed since, for the logs of our own driver (optiscan/core/runlog.py)
git describe --always --exclude '*' --abbrev=7 --dirty=+ > "$B/commit.txt" 2>/dev/null || true
$PY -m PyInstaller --noconfirm --clean --windowed --target-arch "$ARCH" --name "$NAME" \
    --icon "$ROOT/packaging/macos/OptiScan.icns" --osx-bundle-identifier com.nordiclab.optiscan.tester \
    --paths "$ROOT" --add-data "$ROOT/tools/tester/static:static" --add-data "$B/THIRD-PARTY-NOTICES.txt:." --add-data "$B/commit.txt:." \
    --add-data "$B/libusbtrace-universal.dylib:." --add-binary "$B/libusb-1.0.dylib:." \
    --hidden-import usb.backend.libusb1 --hidden-import optiscan.plustek.model135i.of135i --hidden-import optiscan.plustek.model8200i.driver8200i --hidden-import optiscan.plustek.model135i.toggle \
    --hidden-import optiscan.plustek.model135i.strip135i --hidden-import optiscan.picture.wide --hidden-import numpy \
    --exclude-module PIL --exclude-module onnxruntime --exclude-module tkinter \
    --distpath "$B/dist" --workpath "$B/work" --specpath "$B" tools/tester/entry.py >"$B/build.log" 2>&1 ||
    { tail -20 "$B/build.log"; exit 1; }
codesign --force --deep -s - "$B/dist/$NAME.app"
OPTISCAN_SMOKE=1 "$B/dist/$NAME.app/Contents/MacOS/$NAME" | grep 'SMOKE ok'
ditto -c -k --keepParent "$B/dist/$NAME.app" "$B/OptiScan-Scanner-Tester-mac-$ARCH.zip"
ls -l "$B"/*.zip
