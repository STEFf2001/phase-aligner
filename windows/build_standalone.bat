@echo off
rem (Facoltativo / avanzato) Crea "dist\Phase Aligner\Phase Aligner.exe": app autonoma
rem che NON richiede Python sul PC di destinazione. Eseguire su un PC Windows con Python 3.10+.
setlocal
cd /d "%~dp0.."
set "PY=py -3"
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>nul || set "PY=python"
%PY% -m venv build\venv || goto :err
build\venv\Scripts\python -m pip install --quiet -r requirements.txt "pyinstaller>=6" || goto :err
build\venv\Scripts\pyinstaller --noconfirm --clean --windowed --name "Phase Aligner" --icon windows\icon.ico --add-data "gui;gui" --add-data "GUIDA.md;." --hidden-import scipy.signal --hidden-import scipy.optimize --hidden-import scipy.ndimage --collect-data matplotlib phase_aligner_app.py || goto :err
echo.
echo Fatto: dist\Phase Aligner\Phase Aligner.exe  (copia tutta la cartella "dist\Phase Aligner")
pause
exit /b 0
:err
echo ERRORE durante la creazione dellapp autonoma.
pause
exit /b 1
