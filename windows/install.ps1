# ---------------------------------------------------------------------------
#  Installa Phase Aligner su Windows. Si avvia con "Installa Phase Aligner.bat".
#
#  1. cerca Python 3.10 o piu' recente (se manca, apre la pagina di download)
#  2. copia l'app in %LOCALAPPDATA%\PhaseAligner\app
#  3. crea un ambiente Python isolato (venv) e installa le librerie
#  4. crea il collegamento "Phase Aligner" sul Desktop e nel menu Start
#  5. crea il comando da terminale phase-align.cmd (facoltativo, per la CLI)
#
#  Non richiede diritti di amministratore. Rieseguirlo aggiorna l'installazione.
#  (File solo ASCII di proposito: Windows PowerShell 5.1 legge gli script senza BOM come ANSI.)
# ---------------------------------------------------------------------------
$ErrorActionPreference = 'Continue'
$AppName = 'Phase Aligner'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Split-Path -Parent $Here
$Prefix = if ($env:PA_PREFIX) { $env:PA_PREFIX } else { Join-Path $env:LOCALAPPDATA 'PhaseAligner' }
$OnWindows = ($env:OS -eq 'Windows_NT')

function Say([string]$m) { Write-Host ''; Write-Host $m -ForegroundColor Cyan }
function Pause-End { if (-not $env:PA_NO_PAUSE) { Read-Host 'Premi Invio per chiudere' | Out-Null } }
function Fail([string]$m) {
    Write-Host ''; Write-Host "ERRORE: $m" -ForegroundColor Red
    Pause-End; exit 1
}

Say "Installazione di $AppName"
Write-Host "Sorgente : $Src"
Write-Host "Destinaz.: $Prefix"
if (-not (Test-Path (Join-Path $Src 'phase_aligner_app.py'))) {
    Fail "file dell'app non trovati accanto alla cartella 'windows'."
}

# 1) Python >= 3.10 ---------------------------------------------------------
$Py = $null; $PyArgs = @()
foreach ($c in @(@('py', '-3'), @('python'), @('python3'))) {
    $exe = $c[0]
    $extra = @($c | Select-Object -Skip 1)
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
        & $exe @extra -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $Py = $exe; $PyArgs = $extra; break }
    } catch { }
}
if (-not $Py) {
    Write-Host "Serve Python 3.10 o piu' recente. Scarica 'Windows installer (64-bit)' da python.org;"
    Write-Host "durante l'installazione spunta 'Add python.exe to PATH', poi riesegui questo installer."
    if ($OnWindows) { Start-Process 'https://www.python.org/downloads/windows/' }
    Fail 'Python 3.10+ non trovato.'
}
$ver = & $Py @PyArgs -c 'import platform; print(platform.python_version())'
Write-Host "Python   : $Py $($PyArgs -join ' ') ($ver)"

# 2) copia dei file dell'app -------------------------------------------------
Say "Copio i file dell'app"
$App = Join-Path $Prefix 'app'
$New = Join-Path $Prefix 'app.new'
New-Item -ItemType Directory -Force -Path $Prefix | Out-Null
if (Test-Path $New) { Remove-Item -Recurse -Force $New }
New-Item -ItemType Directory -Force -Path $New | Out-Null
Copy-Item -Path (Join-Path $Src '*.py') -Destination $New
Copy-Item -Recurse -Path (Join-Path $Src 'gui') -Destination (Join-Path $New 'gui')
foreach ($f in @('GUIDA.md', 'README.md', 'requirements.txt')) { Copy-Item -Path (Join-Path $Src $f) -Destination $New }
Copy-Item -Path (Join-Path $Here 'icon.ico') -Destination $New
if (Test-Path $App) { Remove-Item -Recurse -Force $App -ErrorAction SilentlyContinue }
if (Test-Path $App) { Fail "impossibile sostituire $App : chiudi Phase Aligner e riprova." }
Rename-Item -Path $New -NewName 'app'

# 3) ambiente Python isolato ------------------------------------------------
Say "Preparo l'ambiente Python (la prima volta richiede qualche minuto)"
$Venv = Join-Path $Prefix 'venv'
if ($OnWindows) {
    $VPy = Join-Path $Venv 'Scripts\python.exe'
    $VPyw = Join-Path $Venv 'Scripts\pythonw.exe'
} else {
    $VPy = Join-Path $Venv 'bin/python'
    $VPyw = $VPy
}
if (-not (Test-Path $VPy)) {
    & $Py @PyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Fail "impossibile creare l'ambiente virtuale." }
}
& $VPy -m pip install --quiet --disable-pip-version-check --upgrade pip
& $VPy -m pip install --quiet --disable-pip-version-check -r (Join-Path $App 'requirements.txt')
if ($LASTEXITCODE -ne 0) { Fail 'installazione delle librerie non riuscita (connessione internet?).' }
& $VPy -c 'import numpy, scipy, soundfile, matplotlib'
if ($LASTEXITCODE -ne 0) { Fail 'le librerie non si importano correttamente.' }
Write-Host 'Librerie installate.'

# 4) avvio e collegamenti ----------------------------------------------------
Say 'Creo i collegamenti'
$AppPy = Join-Path $App 'phase_aligner_app.py'
$Inst = Join-Path $Prefix 'instance.json'
$Log = Join-Path $Prefix 'log.txt'
$LaunchArgs = "`"$AppPy`" --instance-file `"$Inst`" --log-file `"$Log`""

# avvio alternativo (doppio clic) usato anche se i collegamenti non funzionano
$Cmd = Join-Path $Prefix 'Phase Aligner.cmd'
Set-Content -Path $Cmd -Encoding ASCII -Value @(
    '@echo off',
    'start "" "%~dp0venv\Scripts\pythonw.exe" "%~dp0app\phase_aligner_app.py" --instance-file "%~dp0instance.json" --log-file "%~dp0log.txt"'
)
$Bin = Join-Path $Prefix 'bin'
New-Item -ItemType Directory -Force -Path $Bin | Out-Null
Set-Content -Path (Join-Path $Bin 'phase-align.cmd') -Encoding ASCII -Value @(
    '@echo off',
    '"%~dp0..\venv\Scripts\python.exe" "%~dp0..\app\align_cli.py" %*'
)

$made = @()
if ($OnWindows -and -not $env:PA_NO_SHORTCUTS) {
    try {
        $ws = New-Object -ComObject WScript.Shell
        foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
            if (-not $dir) { continue }
            $path = Join-Path $dir "$AppName.lnk"
            $lnk = $ws.CreateShortcut($path)
            $lnk.TargetPath = $VPyw
            $lnk.Arguments = $LaunchArgs
            $lnk.WorkingDirectory = $App
            $lnk.IconLocation = (Join-Path $App 'icon.ico')
            $lnk.Description = 'Allineamento tempo/fase multi-traccia'
            $lnk.Save()
            $made += $path
        }
    } catch {
        Write-Host "Collegamenti non creati ($($_.Exception.Message)). Usa: $Cmd" -ForegroundColor Yellow
    }
}

Say 'Installazione completata'
foreach ($m in $made) { Write-Host "Collegamento: $m" }
Write-Host "Uso         : doppio clic su 'Phase Aligner' (Desktop o menu Start)."
Write-Host "CLI         : `"$(Join-Path $Bin 'phase-align.cmd')`" --help"
Write-Host "Log         : $Log"
Pause-End
exit 0
