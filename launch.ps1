# IDEA MCP Config Center launcher.
# Keep this file ASCII-only: the console codepage may be GBK.
$ErrorActionPreference = 'Stop'

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

function Show-Error($message) {
    Add-Type -AssemblyName System.Windows.Forms | Out-Null
    [System.Windows.Forms.MessageBox]::Show($message, 'IDEA MCP Config Center', 'OK', 'Error') | Out-Null
}

$candidates = @()

# Optional local override: launch.local.ps1 may define $ExtraPythons = @('C:\path\pythonw.exe')
$local = Join-Path $here 'launch.local.ps1'
if (Test-Path $local) {
    try {
        . $local
        if ($ExtraPythons) { $candidates += $ExtraPythons }
    } catch { }
}

$candidates += @(
    (Join-Path $here '.venv\Scripts\pythonw.exe'),
    (Join-Path $here '.venv\Scripts\python.exe'),
    (Join-Path $env:USERPROFILE '.venv\Scripts\pythonw.exe'),
    (Join-Path $env:USERPROFILE '.venv\Scripts\python.exe'),
    'pythonw',
    'python'
)

$python = $null
foreach ($candidate in $candidates) {
    if (-not $candidate) { continue }
    if ($candidate -match '\\' -and -not (Test-Path $candidate)) { continue }
    $exe = $candidate
    if ($candidate -notmatch '\\') {
        $found = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $found) { continue }
        $exe = $found.Source
    }
    try {
        $null = & $exe -c "import webview" 2>&1
        if ($LASTEXITCODE -eq 0) { $python = $exe; break }
    } catch { }
}

if (-not $python) {
    Show-Error "No Python with pywebview found.`n`nRun this once in a terminal:`n  pip install pywebview`n`nor create .venv in this folder."
    exit 1
}

$script = Join-Path $here 'configurator.py'
if (-not (Test-Path $script)) {
    Show-Error "configurator.py is missing next to this launcher."
    exit 1
}

try {
    Start-Process -FilePath $python -ArgumentList @("`"$script`"") -WorkingDirectory $here -WindowStyle Hidden
} catch {
    Show-Error "Failed to start: $($_.Exception.Message)"
    exit 1
}
