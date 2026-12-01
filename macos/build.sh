#!/usr/bin/env bash
# Build dist/GeoWarden-<version>-macos-universal.pkg. Run on macOS 13+ with Xcode
# (or the Command Line Tools) and a universal2 Python that has PyInstaller installed:
#   PYTHON=/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 macos/build.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT_DIR=$PWD
PY=${PYTHON:-python3}
VERSION=$("$PY" -c 'import geowarden; print(geowarden.__version__)')
OUT=$ROOT_DIR/build/macos
rm -rf "$OUT"
mkdir -p "$OUT" dist

echo "==> Menu-bar app (Swift, arm64 + x86_64)"
SDK=$(xcrun --sdk macosx --show-sdk-path)
for arch in arm64 x86_64; do
  xcrun swiftc -swift-version 5 -O -parse-as-library -sdk "$SDK" \
    -target "$arch-apple-macos13.0" -o "$OUT/GeoWarden-$arch" macos/GeoWarden/*.swift
done
APP="$OUT/root/Applications/GeoWarden.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/locales"
lipo -create -output "$APP/Contents/MacOS/GeoWarden" "$OUT/GeoWarden-arm64" "$OUT/GeoWarden-x86_64"
sed "s/@VERSION@/$VERSION/" macos/Info.plist.in > "$APP/Contents/Info.plist"
iconutil -c icns macos/AppIcon.iconset -o "$APP/Contents/Resources/AppIcon.icns"
cp geowarden/locales/*.json "$APP/Contents/Resources/locales/"
cp geowarden/data/iso3166.tab "$APP/Contents/Resources/"
codesign --force --deep --sign - "$APP"   # ad-hoc: required to run on Apple Silicon

echo "==> Service and CLI (PyInstaller, universal2)"
# Entry scripts must not be named after the package: a script called geowarden.py would
# shadow the geowarden package inside the frozen binary ("No module named 'geowarden.cli'").
for spec in geowardend:geowardend geowarden:geowarden_cli; do
  name=${spec%%:*} entry=${spec#*:}
  "$PY" -m PyInstaller --noconfirm --onefile --name "$name" --target-arch universal2 \
    --paths "$ROOT_DIR" \
    --add-data "$ROOT_DIR/geowarden/locales:geowarden/locales" \
    --add-data "$ROOT_DIR/geowarden/data:geowarden/data" \
    --hidden-import geowarden.enforce.pf \
    --exclude-module gi --exclude-module geowarden.gui \
    --distpath "$OUT/dist" --workpath "$OUT/work" --specpath "$OUT/spec" \
    "macos/entry/$entry.py"
done

echo "==> Package"
SUPPORT="$OUT/root/Library/Application Support/GeoWarden"
mkdir -p "$SUPPORT/bin" "$OUT/root/Library/LaunchDaemons" "$OUT/root/Library/LaunchAgents"
cp "$OUT/dist/geowardend" "$OUT/dist/geowarden" "$SUPPORT/bin/"
cp macos/pkg/uninstall.sh "$SUPPORT/"
cp README.md "$SUPPORT/"
cp macos/launchd/io.github.geowarden.daemon.plist "$OUT/root/Library/LaunchDaemons/"
cp macos/launchd/io.github.geowarden.menubar.plist "$OUT/root/Library/LaunchAgents/"
PKG="dist/GeoWarden-$VERSION-macos-universal.pkg"
pkgbuild --root "$OUT/root" --scripts macos/pkg/scripts \
  --identifier io.github.geowarden.pkg --version "$VERSION" \
  --ownership recommended --install-location / "$PKG"
shasum -a 256 "$PKG" | tee "$PKG.sha256"
echo "$PKG"
