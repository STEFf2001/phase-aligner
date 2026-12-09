#!/bin/bash
# ---------------------------------------------------------------------------
#  Installa Phase Aligner su macOS (doppio clic su questo file).
#
#  Cosa fa:
#   1. cerca Python 3.10 o piu' recente (se manca, apre la pagina di download)
#   2. copia l'app in  ~/Library/Application Support/PhaseAligner/app
#   3. crea un ambiente Python isolato (venv) e installa le librerie
#   4. crea l'app "Phase Aligner" in ~/Applications (Applicazioni dell'utente)
#   5. crea il comando da Terminale  phase-align  (facoltativo, per la CLI)
#
#  Non richiede la password di amministratore e non modifica il Python di sistema.
#  Rieseguirlo aggiorna l'installazione.
# ---------------------------------------------------------------------------
set -euo pipefail

APP_NAME="Phase Aligner"
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/.." && pwd)"
PREFIX="${PA_PREFIX:-$HOME/Library/Application Support/PhaseAligner}"
APPS_DIR="${PA_APPS_DIR:-$HOME/Applications}"
BUNDLE="$APPS_DIR/$APP_NAME.app"

say()  { printf "\n\033[1m%s\033[0m\n" "$*"; }
fail() { printf "\n\033[31mERRORE:\033[0m %s\n" "$*"; echo; read -r -p "Premi Invio per chiudere..." _ || true; exit 1; }

say "Installazione di $APP_NAME"
echo "Sorgente : $SRC"
echo "Destinaz.: $PREFIX"
[ -f "$SRC/phase_aligner_app.py" ] || fail "file dell'app non trovati accanto alla cartella 'mac'."

# 1) Python >= 3.10 ---------------------------------------------------------
PY=""
for c in python3.13 python3.12 python3.11 python3.10 \
         /Library/Frameworks/Python.framework/Versions/3.1[0-9]/bin/python3 \
         /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
  if command -v "$c" >/dev/null 2>&1; then
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$(command -v "$c")"; break
    fi
  fi
done
if [ -z "$PY" ]; then
  echo "Serve Python 3.10 o piu' recente. Scarica l'installer 'macOS 64-bit universal2'"
  echo "da python.org, installalo e poi fai di nuovo doppio clic su questo file."
  if command -v open >/dev/null 2>&1; then open "https://www.python.org/downloads/macos/"; fi
  fail "Python 3.10+ non trovato."
fi
echo "Python   : $PY ($("$PY" -c 'import platform; print(platform.python_version())'))"

# 2) copia dei file dell'app -------------------------------------------------
say "Copio i file dell'app"
mkdir -p "$PREFIX"
rm -rf "$PREFIX/app.new"
mkdir -p "$PREFIX/app.new"
cp "$SRC"/*.py "$PREFIX/app.new/"
cp -R "$SRC/gui" "$PREFIX/app.new/gui"
cp "$SRC/GUIDA.md" "$SRC/README.md" "$SRC/requirements.txt" "$PREFIX/app.new/"
rm -rf "$PREFIX/app"
mv "$PREFIX/app.new" "$PREFIX/app"

# 3) ambiente Python isolato ------------------------------------------------
say "Preparo l'ambiente Python (la prima volta richiede qualche minuto)"
if [ ! -x "$PREFIX/venv/bin/python" ]; then
  "$PY" -m venv "$PREFIX/venv" || fail "impossibile creare l'ambiente virtuale."
fi
VPY="$PREFIX/venv/bin/python"
"$VPY" -m pip install --quiet --upgrade pip || fail "aggiornamento di pip non riuscito (connessione?)."
"$VPY" -m pip install --quiet -r "$PREFIX/app/requirements.txt" || fail "installazione delle librerie non riuscita."
"$VPY" -c "import numpy, scipy, soundfile, matplotlib" || fail "le librerie non si importano correttamente."
echo "Librerie installate."

# 4) app in Applicazioni -----------------------------------------------------
say "Creo l'app in $APPS_DIR"
mkdir -p "$APPS_DIR"
rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
VERSION="$("$VPY" -c "import sys; sys.path.insert(0, '$PREFIX/app'); import version; print(version.__version__)" 2>/dev/null || echo 0)"

cat > "$BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>local.phasealigner.app</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>PhaseAligner</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSUIElement</key><true/>
  <key>LSMinimumSystemVersion</key><string>10.15</string>
</dict>
</plist>
PLIST

{
  echo '#!/bin/bash'
  echo '# Avvia Phase Aligner: server locale + pagina nel browser predefinito.'
  printf 'PREFIX=%q\n' "$PREFIX"
  echo 'exec "$PREFIX/venv/bin/python" "$PREFIX/app/phase_aligner_app.py" \'
  echo '     --instance-file "$PREFIX/instance.json" >> "$PREFIX/log.txt" 2>&1'
} > "$BUNDLE/Contents/MacOS/PhaseAligner"
chmod +x "$BUNDLE/Contents/MacOS/PhaseAligner"

# icona (solo su macOS, se gli strumenti di sistema sono disponibili)
if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1 && [ -f "$HERE/icon.png" ]; then
  ICONSET="$(mktemp -d)/AppIcon.iconset"
  mkdir -p "$ICONSET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$HERE/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$HERE/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$BUNDLE/Contents/Resources/AppIcon.icns" || true
fi
if command -v xattr >/dev/null 2>&1; then xattr -dr com.apple.quarantine "$BUNDLE" 2>/dev/null || true; fi

# 5) comando da Terminale ----------------------------------------------------
mkdir -p "$PREFIX/bin"
{
  echo '#!/bin/bash'
  printf 'PREFIX=%q\n' "$PREFIX"
  echo 'exec "$PREFIX/venv/bin/python" "$PREFIX/app/align_cli.py" "$@"'
} > "$PREFIX/bin/phase-align"
chmod +x "$PREFIX/bin/phase-align"

say "Installazione completata"
echo "App         : $BUNDLE"
echo "Uso         : apri 'Phase Aligner' da Applicazioni (o con Spotlight)."
echo "CLI         : \"$PREFIX/bin/phase-align\" --help"
echo "Log         : $PREFIX/log.txt"
if [ -z "${PA_NO_OPEN:-}" ] && command -v open >/dev/null 2>&1; then open "$APPS_DIR"; fi
echo
if [ -t 0 ] && [ -z "${PA_NO_OPEN:-}" ]; then read -r -p "Premi Invio per chiudere..." _ || true; fi
