<#
  Removes this Night Shift program folder and its shortcuts. Your data folder (runs, plugins, bootstraps) stays,
  unless you pass -RemoveData and confirm. Run it from the program folder:
    powershell -ExecutionPolicy Bypass -File "<programmamap>\Uninstall.ps1" [-RemoveData] [-Yes]
#>
[CmdletBinding()]
param([switch]$RemoveData, [switch]$Yes)
$ErrorActionPreference = 'Stop'
$App = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $App 'nightshift.py'))) { Write-Host 'Dit script hoort in de Night Shift-programmamap.' -ForegroundColor Red; exit 1 }
$cfg = $null; try { $cfg = Get-Content (Join-Path $App 'paths.json') -Raw | ConvertFrom-Json } catch {}
$Home_ = if ($cfg) { $cfg.home } else { $null }

if ($Home_ -and (Test-Path (Join-Path $Home_ 'Runs\active.lock'))) { Write-Host 'Er loopt nog een run. Stop die eerst.' -ForegroundColor Red; exit 1 }
$svc = if ($Home_) { Join-Path $Home_ 'service.json' } else { $null }
if ($svc -and (Test-Path $svc)) {
  try { $pid_ = (Get-Content $svc -Raw | ConvertFrom-Json).pid; if (Get-Process -Id $pid_ -ErrorAction SilentlyContinue) { Write-Host "De Mission Control-service draait nog (pid $pid_). Stop hem via Instellingen › Service stoppen." -ForegroundColor Yellow; exit 1 } } catch {}
}

Write-Host "Verwijderen: $App"
if ($RemoveData -and $Home_) { Write-Host "Ook je gegevens: $Home_  (alle runs!)" -ForegroundColor Yellow }
if (-not $Yes) { $a = Read-Host 'Doorgaan? [J/N]'; if ($a -notmatch '^(j|y)') { Write-Host 'Afgebroken.'; exit 0 } }

foreach ($dir in @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('Programs')) 'Night Shift'))) {
  foreach ($n in 'NightShift.lnk', 'NightShift Mission Control.lnk', 'NightShift (klassiek).lnk') {
    $p = Join-Path $dir $n
    if (Test-Path $p) {
      $t = (New-Object -ComObject WScript.Shell).CreateShortcut($p).Arguments
      if ($t -like "*$App*") { Remove-Item $p -Force }
    }
  }
}
$sm = Join-Path ([Environment]::GetFolderPath('Programs')) 'Night Shift'
if ((Test-Path $sm) -and -not (Get-ChildItem $sm)) { Remove-Item $sm -Force }

if ($RemoveData -and $Home_ -and (Test-Path $Home_)) {
  $b = if ($Yes) { 'VERWIJDER' } else { Read-Host "Typ VERWIJDER om $Home_ definitief te wissen" }
  if ($b -eq 'VERWIJDER') { Remove-Item $Home_ -Recurse -Force; Write-Host 'Gegevens verwijderd.' } else { Write-Host 'Gegevens blijven staan.' }
}
Set-Location ([IO.Path]::GetTempPath())
Remove-Item $App -Recurse -Force
Write-Host 'Night Shift is verwijderd.' -ForegroundColor Green
if (-not $Yes) { Read-Host 'Druk op Enter om te sluiten' | Out-Null }
