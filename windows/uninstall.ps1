# Rimuove Phase Aligner (app, ambiente Python, log, collegamenti).
# I WAV esportati NON vengono toccati. Si avvia con "Disinstalla Phase Aligner.bat".
$ErrorActionPreference = 'Continue'
$AppName = 'Phase Aligner'
$Prefix = if ($env:PA_PREFIX) { $env:PA_PREFIX } else { Join-Path $env:LOCALAPPDATA 'PhaseAligner' }
$links = @()
if ($env:OS -eq 'Windows_NT') {
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
        if ($dir) { $links += (Join-Path $dir "$AppName.lnk") }
    }
}

Write-Host 'Verranno rimossi:'
Write-Host "  $Prefix"
foreach ($l in $links) { Write-Host "  $l" }
Write-Host 'I file esportati (es. Musica\Phase Aligner) restano dove sono.'
if (-not $env:PA_YES) {
    $ans = Read-Host 'Confermi? [s/N]'
    if ($ans -notmatch '^(s|si)$') { Write-Host 'Annullato.'; exit 0 }
}

# chiude l'app se e' aperta (altrimenti alcuni file restano bloccati)
$inst = Join-Path $Prefix 'instance.json'
if (Test-Path $inst) {
    try {
        $i = Get-Content -Raw $inst | ConvertFrom-Json
        Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$($i.base)/api/quit" `
            -Headers @{ 'X-Token' = $i.token } -Body '{}' -TimeoutSec 3 | Out-Null
        Start-Sleep -Seconds 2
    } catch { }
}

Remove-Item -Recurse -Force $Prefix -ErrorAction SilentlyContinue
foreach ($l in $links) { Remove-Item -Force $l -ErrorAction SilentlyContinue }
if (Test-Path $Prefix) {
    Write-Host "Alcuni file non sono stati rimossi: chiudi Phase Aligner e riprova ($Prefix)." -ForegroundColor Yellow
} else {
    Write-Host "Phase Aligner e' stato disinstallato."
}
if (-not $env:PA_NO_PAUSE) { Read-Host 'Premi Invio per chiudere' | Out-Null }
