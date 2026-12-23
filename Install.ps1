<#
  Night Shift installer (Windows PowerShell 5.1 and PowerShell 7).
  Copies the program from this package to <Root>\Launcher\NightShift-<version>, writes paths.json (data in <Root>\NightShift),
  checks the required software and makes shortcuts. Nothing is started; software is only installed (winget) after an explicit "J".

  Usage:  Install.cmd                       (interactive)
          powershell -ExecutionPolicy Bypass -File Install.ps1 -Root "D:\AI-Development" -Yes [-NoShortcuts] [-SkipPrereqs]
#>
[CmdletBinding()]
param(
  [string]$Root = '',
  [switch]$Yes,
  [switch]$NoShortcuts,
  [switch]$SkipPrereqs
)
$ErrorActionPreference = 'Stop'
$Pkg = Split-Path -Parent $MyInvocation.MyCommand.Path
$Src = Join-Path $Pkg 'app'
$Version = [string](Get-Content (Join-Path $Pkg "VERSION.txt") -ErrorAction SilentlyContinue | Select-Object -First 1)
if (-not $Version) { $Version = 'onbekend' }

function Say($t, $c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Ask($q, $default = 'N') {
  if ($Yes) { return $false }
  $a = Read-Host "$q [J/N] (standaard $default)"
  if (-not $a) { $a = $default }
  return $a -match '^(j|y)'
}
function Have($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function Winget($id, $name) {
  if (-not (Have 'winget')) { Say "  winget ontbreekt: installeer $name zelf (zie docs\INSTALLATIE.md)." 'Yellow'; return }
  if (Ask "  $name nu installeren met winget ($id)?") {
    & winget install --id $id -e --accept-package-agreements --accept-source-agreements
  }
}

Say ''
Say "Night Shift $Version installeren" 'Cyan'
Say '----------------------------------------'
if (-not (Test-Path (Join-Path $Src 'nightshift.py'))) { Say "De map 'app' ontbreekt naast Install.ps1. Pak de hele zip uit en probeer opnieuw." 'Red'; exit 1 }

# ---------- 1. Python ----------
function Find-Python {
  $cands = @()
  if (Have 'py') { try { $p = (& py -3 -c "import sys;print(sys.executable)" 2>$null); if ($p) { $cands += $p.Trim() } } catch {} }
  if (Have 'python') { try { $p = (& python -c "import sys;print(sys.executable)" 2>$null); if ($p) { $cands += $p.Trim() } } catch {} }
  foreach ($v in '314', '313', '312') { $cands += (Join-Path $env:LOCALAPPDATA "Programs\Python\Python$v\python.exe"); $cands += "C:\Program Files\Python$v\python.exe" }
  foreach ($c in $cands) {
    if (-not $c -or -not (Test-Path $c) -or $c -like '*WindowsApps*') { continue }
    try {
      $ok = (& $c -c "import sys,tkinter;print(1 if sys.version_info>=(3,12) else 0)" 2>$null)
      if ($ok -and $ok.Trim() -eq '1') { return $c }
    } catch {}
  }
  return $null
}
$Py = Find-Python
if (-not $Py -and -not $SkipPrereqs) {
  Say 'Python 3.12+ (met tkinter) niet gevonden. Dat is verplicht.' 'Yellow'
  Winget 'Python.Python.3.12' 'Python 3.12'
  $Py = Find-Python
}
if (-not $Py) { Say 'Python 3.12 of nieuwer is nodig. Installeer het (python.org of winget install Python.Python.3.12) en start Install.cmd opnieuw.' 'Red'; exit 1 }
$Pyw = Join-Path (Split-Path $Py) 'pythonw.exe'; if (-not (Test-Path $Pyw)) { $Pyw = $Py }
Say "Python:  $Py" 'Green'

# ---------- 2. Other software ----------
if (-not $SkipPrereqs) {
  $checks = @(
    @{ Name = 'Docker Desktop'; Cmd = 'docker'; Id = 'Docker.DockerDesktop'; Need = 'verplicht voor runs' },
    @{ Name = 'Ollama';         Cmd = 'ollama'; Id = 'Ollama.Ollama';        Need = 'verplicht (lokaal model)' },
    @{ Name = 'Git';            Cmd = 'git';    Id = 'Git.Git';              Need = 'verplicht' },
    @{ Name = 'Node.js';        Cmd = 'node';   Id = 'OpenJS.NodeJS.LTS';    Need = 'optioneel (Codex, MCP)' }
  )
  foreach ($c in $checks) {
    if (Have $c.Cmd) { Say ("{0,-15} gevonden" -f $c.Name) 'Green' }
    else { Say ("{0,-15} ontbreekt — {1}" -f $c.Name, $c.Need) 'Yellow'; Winget $c.Id $c.Name }
  }
  if (Have 'codex') { Say ('{0,-15} gevonden' -f 'Codex CLI') 'Green' } else { Say ('{0,-15} ontbreekt — optioneel: npm i -g @openai/codex  en daarna  codex login' -f 'Codex CLI') 'DarkGray' }
  $edge = @("${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe", "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
  if ($edge) { Say ('{0,-15} gevonden' -f 'Edge') 'Green' } else { Say ('{0,-15} ontbreekt — Mission Control opent dan in je standaardbrowser' -f 'Edge') 'DarkGray' }
}

# ---------- 3. Where ----------
if (-not $Root) {
  $def = Join-Path $env:USERPROFILE 'AI-Development'
  if ($Yes) { $Root = $def } else {
    $r = Read-Host "Hoofdmap voor Night Shift (Enter = $def)"
    $Root = if ($r) { $r.Trim('"', ' ') } else { $def }
  }
}
$Root = [IO.Path]::GetFullPath($Root)
$App = Join-Path $Root "Launcher\NightShift-$Version"
$Home_ = Join-Path $Root 'NightShift'
Say ''
Say "Programma: $App"
Say "Gegevens:  $Home_  (runs, wachtrij, plugins, eigen bootstraps)"
if (-not $Yes) { if (-not (Ask 'Doorgaan?' 'J')) { Say 'Afgebroken; er is niets veranderd.'; exit 0 } }

$lock = Join-Path $Home_ 'Runs\active.lock'
if (Test-Path $lock) { Say 'LET OP: er loopt een run (of er ligt een achtergebleven lock). Installeren raakt die run niet; start pas daarna een nieuwe.' 'Yellow' }

# ---------- 4. Copy ----------
New-Item -ItemType Directory -Force -Path $App | Out-Null
$keep = @('paths.json', 'settings.json')
$rc = (Start-Process robocopy -ArgumentList @("`"$Src`"", "`"$App`"", '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP', '/XD', 'intelligence-data', '__pycache__', '/XF', 'paths.json', 'settings.json') -NoNewWindow -Wait -PassThru).ExitCode
if ($rc -ge 8) { Say "Kopiëren mislukt (robocopy $rc)." 'Red'; exit 1 }
Copy-Item (Join-Path $Pkg 'Uninstall.ps1') $App -Force
foreach ($f in 'README.md', 'LICENSE', 'THIRD-PARTY-NOTICES.md') { Copy-Item (Join-Path $Pkg $f) $App -Force }
foreach ($d in 'Runs', 'plugins', 'bootstraps') { New-Item -ItemType Directory -Force -Path (Join-Path $Home_ $d) | Out-Null }
$paths = [ordered]@{ home = $Home_; root = $Root; installed = (Get-Date).ToString('s'); version = $Version; python = $Py }
($paths | ConvertTo-Json) | Set-Content -Path (Join-Path $App 'paths.json') -Encoding UTF8
Say 'Bestanden gekopieerd.' 'Green'

# ---------- 4b. Leergegevens (intelligence-data) ----------
# Each version has its own program folder and the copy above skips intelligence-data, so an upgrade would start
# with an empty learning store. Copy (never move) it from the newest earlier install: the old version keeps its own
# copy and keeps working, so going back is simply starting the old version. Stop the old service before upgrading.
$IData = Join-Path $App 'intelligence-data'
if (-not (Test-Path (Join-Path $IData 'intelligence.sqlite3'))) {
  $prev = Get-ChildItem (Join-Path $Root 'Launcher') -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -ne $App -and (Test-Path (Join-Path $_.FullName 'nightshift.py')) -and (Test-Path (Join-Path $_.FullName 'intelligence-data\intelligence.sqlite3')) } |
    Sort-Object { (Get-Item (Join-Path $_.FullName 'intelligence-data\intelligence.sqlite3')).LastWriteTime } -Descending | Select-Object -First 1
  if ($prev) {
    $rc = (Start-Process robocopy -ArgumentList @("`"$(Join-Path $prev.FullName 'intelligence-data')`"", "`"$IData`"", '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP') -Wait -PassThru -NoNewWindow).ExitCode
    if ($rc -ge 8) { Say "Leergegevens overnemen mislukt (robocopy $rc); de nieuwe versie begint met een lege leeropslag." 'Yellow' }
    else { Say "Leergegevens overgenomen uit $($prev.Name) (kopie; die versie blijft ongewijzigd)." 'Green' }
  }
}

# ---------- 5. Verify ----------
Push-Location $App
try {
  $out = & $Py -B -c "import nightshift_paths as p, nightshift, nightshift_control, nightshift_service, nightshift_v2ops, nightshift_api, nsctl; print(p.home()); print(p.v2_dist())" 2>&1
  if ($LASTEXITCODE -ne 0) { Say "Controle mislukt:`n$out" 'Red'; exit 1 }
  $lines = @($out)
  if ($lines[0].Trim() -ne $Home_) { Say "Waarschuwing: gegevensmap wordt gelezen als $($lines[0]) (omgevingsvariabele NIGHTSHIFT_HOME?)" 'Yellow' }
  Say "Modules laden OK · gegevens: $($lines[0]) · interface: $($lines[1])" 'Green'
} finally { Pop-Location }

# ---------- 6. Shortcuts ----------
if (-not $NoShortcuts) {
  $ws = New-Object -ComObject WScript.Shell
  $ico = Join-Path $App 'nightshift.ico'
  $startDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'Night Shift'
  New-Item -ItemType Directory -Force -Path $startDir | Out-Null
  $links = @(
    @{ Name = 'NightShift Mission Control'; Args = "`"$App\nightshift_service.py`" --open"; Desc = 'Night Shift Mission Control (V2)' },
    @{ Name = 'NightShift (klassiek)';      Args = "`"$App\control_center.pyw`" --nightshift"; Desc = 'Night Shift V1.1' }
  )
  foreach ($l in $links) {
    $s = $ws.CreateShortcut((Join-Path $startDir ($l.Name + '.lnk')))
    $s.TargetPath = $Pyw; $s.Arguments = $l.Args; $s.WorkingDirectory = $App; $s.IconLocation = "$ico,0"; $s.Description = $l.Desc; $s.Save()
  }
  # Desktop: one icon only, "NightShift", which opens Mission Control
  $s = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'NightShift.lnk'))
  $s.TargetPath = $Pyw; $s.Arguments = $links[0].Args; $s.WorkingDirectory = $App; $s.IconLocation = "$ico,0"; $s.Description = $links[0].Desc; $s.Save()
  Say 'Snelkoppelingen gemaakt (bureaublad: NightShift; Startmenu › Night Shift: Mission Control en klassiek).' 'Green'
}

Say ''
Say "Klaar. Night Shift $Version staat in $App" 'Cyan'
Say 'Er is niets gestart of gedownload.'
Say 'Volgende stappen (docs\INSTALLATIE.md):'
Say '  1. Start Docker Desktop en wacht op "Engine running".'
Say '  2. Haal een model op:  ollama pull qwen3.5:9b   (of een ander model dat in je GPU past)'
Say '  3. Open "NightShift Mission Control" en laad de bootstrap "Voorbeeld — portfolio-website vanaf nul".'
if (-not $Yes) { Read-Host 'Druk op Enter om te sluiten' | Out-Null }
