#!/bin/bash
# Rimuove Phase Aligner (app, ambiente Python, log). I WAV esportati NON vengono toccati.
set -euo pipefail
PREFIX="${PA_PREFIX:-$HOME/Library/Application Support/PhaseAligner}"
APPS_DIR="${PA_APPS_DIR:-$HOME/Applications}"
BUNDLE="$APPS_DIR/Phase Aligner.app"

echo "Verranno rimossi:"
echo "  $BUNDLE"
echo "  $PREFIX"
echo "I file esportati (es. ~/Music/Phase Aligner) restano dove sono."
if [ -z "${PA_YES:-}" ]; then
  read -r -p "Confermi? [s/N] " ans
  case "$ans" in s|S|si|SI|Si) ;; *) echo "Annullato."; exit 0 ;; esac
fi
rm -rf "$BUNDLE" "$PREFIX"
echo "Phase Aligner e' stato disinstallato."
