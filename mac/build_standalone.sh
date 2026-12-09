#!/bin/bash
# ---------------------------------------------------------------------------
#  (Facoltativo / avanzato) Crea un'app autonoma "Phase Aligner.app" e un .dmg
#  che NON richiedono Python sul Mac di destinazione.
#  Va eseguito su un Mac, dalla cartella del progetto:
#
#      bash mac/build_standalone.sh
#
#  Risultato: dist/Phase Aligner.app  e  dist/PhaseAligner-<versione>.dmg
#  L'app NON e' firmata/notarizzata: al primo avvio usa tasto destro > Apri.
#  Viene creata per l'architettura del Mac su cui la costruisci (Apple Silicon
#  oppure Intel).
# ---------------------------------------------------------------------------
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
  echo "Serve Python 3.10+ (python.org o Homebrew)"; exit 1; }

BUILD_VENV="$ROOT/build/venv"
"$PY" -m venv "$BUILD_VENV"
"$BUILD_VENV/bin/python" -m pip install --quiet --upgrade pip
"$BUILD_VENV/bin/python" -m pip install --quiet -r requirements.txt "pyinstaller>=6"

VERSION="$("$BUILD_VENV/bin/python" -c 'import version; print(version.__version__)')"
ICON_ARGS=()
if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
  ICONSET="$ROOT/build/AppIcon.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
  for s in 16 32 128 256 512; do
    sips -z $s $s mac/icon.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) mac/icon.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$ROOT/build/AppIcon.icns"
  ICON_ARGS=(--icon "$ROOT/build/AppIcon.icns")
fi

"$BUILD_VENV/bin/pyinstaller" --noconfirm --clean --windowed \
  --name "Phase Aligner" \
  --osx-bundle-identifier local.phasealigner.app \
  --add-data "gui:gui" --add-data "GUIDA.md:." \
  --hidden-import scipy.signal --hidden-import scipy.optimize --hidden-import scipy.ndimage \
  --collect-data matplotlib \
  ${ICON_ARGS[@]+"${ICON_ARGS[@]}"} \
  phase_aligner_app.py

APP="dist/Phase Aligner.app"
if [ -d "$APP" ] && command -v plutil >/dev/null 2>&1; then
  plutil -replace LSUIElement -bool true "$APP/Contents/Info.plist"
  plutil -replace CFBundleShortVersionString -string "$VERSION" "$APP/Contents/Info.plist"
  plutil -replace CFBundleVersion -string "$VERSION" "$APP/Contents/Info.plist"
  # l'Info.plist modificato invalida la firma ad-hoc di PyInstaller: su Apple Silicon
  # un'app con firma non valida viene bloccata, quindi si rifirma (ad-hoc, senza account Apple)
  codesign --force --deep --sign - "$APP"
  codesign --verify --deep --strict "$APP"
fi
if [ -d "$APP" ] && command -v hdiutil >/dev/null 2>&1; then
  ARCH="${PA_ARCH:-$(uname -m)}"
  STAGE="build/dmg"; rm -rf "$STAGE"; mkdir -p "$STAGE"
  cp -R "$APP" "$STAGE/"
  ln -s /Applications "$STAGE/Applicazioni"
  hdiutil create -volname "Phase Aligner" -srcfolder "$STAGE" -ov -format UDZO \
    "dist/PhaseAligner-$VERSION-mac-$ARCH.dmg"
fi
echo "Fatto: $(ls -d dist/* 2>/dev/null | tr '\n' ' ')"
