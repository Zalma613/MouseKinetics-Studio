#!/bin/bash
# MouseKinetics Studio.app + .dmg for macOS (Apple silicon), with its own Python.
#   packaging/macos/build_app.sh <output folder>
# The app runs the bundled Python with the studio installed into it; the analysis packages (PyTorch etc.) are
# installed on first use by the studio's one-click install into the user's own Python folder, not into the app.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$(mkdir -p "${1:-dist}" && cd "${1:-dist}" && pwd)"
HOSTPY="${HOSTPY:-python3}"
VERSION="$("$HOSTPY" -c "import re,sys; print(re.search(r'__version__ = \"(.+?)\"', open(sys.argv[1]).read()).group(1))" "$ROOT/mousekinetics/__init__.py")"
APP="$OUT/MouseKinetics Studio.app"
RES="$APP/Contents/Resources"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$RES"

"$HOSTPY" "$ROOT/packaging/fetch_python.py" aarch64-apple-darwin "$RES"
PY="$RES/python/bin/python3"
"$PY" -m pip install --upgrade pip --quiet
"$PY" -m pip install "$ROOT" --quiet
"$PY" -c "import mousekinetics, fastapi, cv2, tkinter; print('studio', mousekinetics.__version__, 'ok')"
# pip records where it installed from (the build folder); a public download must not carry such paths
find "$RES/python" -name direct_url.json -path "*dist-info*" -delete

cp "$ROOT/mousekinetics/assets/icon.icns" "$RES/icon.icns"
cat > "$APP/Contents/MacOS/MouseKinetics Studio" <<'SH'
#!/bin/bash
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
export MKS_PIP_USER=1
cd "$HOME"
exec "$RES/python/bin/python3" -m mousekinetics "$@"
SH
chmod +x "$APP/Contents/MacOS/MouseKinetics Studio"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>MouseKinetics Studio</string>
  <key>CFBundleDisplayName</key><string>MouseKinetics Studio</string>
  <key>CFBundleIdentifier</key><string>io.github.mousekinetics.studio</string>
  <key>CFBundleExecutable</key><string>MouseKinetics Studio</string>
  <key>CFBundleIconFile</key><string>icon.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSCameraUsageDescription</key><string>A MouseKinetics Studio a kamerával veszi fel a kísérleteket.</string>
</dict></plist>
PLIST
find "$RES/python" -name "__pycache__" -type d -prune -exec rm -rf {} +
# no path of the build machine's home folder may be in the download (except the build folder itself)
if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
  "$HOSTPY" "$ROOT/packaging/check_paths.py" "$RES" "$ROOT" "$OUT"
else
  "$HOSTPY" "$ROOT/packaging/check_paths.py" "$RES" "$HOME" "$OUT"
fi
codesign --force --deep --sign - "$APP"   # ad-hoc signature: required to run on Apple silicon
DMG="$OUT/MouseKinetics-Studio-$VERSION-macOS.dmg"
rm -f "$DMG"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "MouseKinetics Studio" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
echo "kész: $DMG"
