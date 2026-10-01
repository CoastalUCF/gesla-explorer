<#
.SYNOPSIS
    Start GESLA Explorer locally with the development server.

.DESCRIPTION
    Finds a Python interpreter (3.10 or newer) that has the required packages,
    then starts the app at http://127.0.0.1:<Port>/ and opens it in the browser.
    Interpreters are tried in this order, and the first usable one is taken:

      1. the -Python argument (only this one is tried when it is given)
      2. the GESLA_PYTHON environment variable
      3. .venv in the repository (created by -Setup)
      4. the active conda environment
      5. python / python3 on PATH and the py launcher
      6. common Anaconda, Miniconda and python.org install folders

    When no interpreter has the packages, run once with -Setup: it creates
    .venv inside the repository and installs requirements.txt into it.

    If PowerShell refuses to run scripts on this computer, double-click
    scripts\run_local.bat instead; it accepts the same options.

.EXAMPLE
    .\scripts\run_local.ps1
.EXAMPLE
    .\scripts\run_local.ps1 -Port 5050 -NoBrowser
.EXAMPLE
    .\scripts\run_local.ps1 -Python C:\ProgramData\anaconda3\python.exe
.EXAMPLE
    .\scripts\run_local.ps1 -Setup
#>
param(
    [int]$Port = 5000,
    [string]$Python = "",
    [switch]$NoBrowser,
    [switch]$Setup
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $Repo ".venv\Scripts\python.exe"
$Required = @("flask", "numpy", "pandas", "pyarrow", "scipy")

# Prints the missing packages; exit code 0 = usable, 2 = Python too old, 3 = packages missing.
$ProbeCode = "import sys, importlib.util as u; m = [n for n in sys.argv[1:] if u.find_spec(n) is None]; " +
             "print(','.join(m)); sys.exit(2 if sys.version_info < (3, 10) else (3 if m else 0))"

function Test-Python([string]$Exe) {
    # Returns @{ Code; Missing }. Code -1 means the file is not a working Python
    # (for example the Microsoft Store shortcut that only prints "Python was not found").
    $ErrorActionPreference = "Continue"
    try {
        $out = & $Exe -c $ProbeCode @Required 2>$null
        $code = $LASTEXITCODE
    } catch {
        return @{ Code = -1; Missing = "" }
    }
    if ($code -ne 0 -and $code -ne 2 -and $code -ne 3) { $code = -1 }
    return @{ Code = $code; Missing = (($out | Select-Object -Last 1) -as [string]) }
}

function Get-Candidates {
    $list = New-Object System.Collections.Generic.List[string]
    $seen = New-Object System.Collections.Generic.HashSet[string]([StringComparer]::OrdinalIgnoreCase)
    $add = {
        param([string]$Path)
        if ($Path -and (Test-Path -LiteralPath $Path -PathType Leaf) -and $seen.Add($Path)) { $list.Add($Path) }
    }

    if ($Python) {
        $cmd = Get-Command $Python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { & $add $cmd.Source } else { & $add $Python }
        if ($list.Count -eq 0) { $list.Add($Python) }   # reported as "not a working Python"
        return $list
    }

    & $add $env:GESLA_PYTHON
    & $add $VenvPython
    if ($env:CONDA_PREFIX) { & $add (Join-Path $env:CONDA_PREFIX "python.exe") }
    foreach ($cmd in @(Get-Command python, python3 -CommandType Application -All -ErrorAction SilentlyContinue)) {
        & $add $cmd.Source
    }
    if (Get-Command py -CommandType Application -ErrorAction SilentlyContinue) {
        $ErrorActionPreference = "Continue"
        $pyExe = & py -3 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0) { & $add (($pyExe | Select-Object -Last 1) -as [string]) }
    }
    foreach ($base in @($env:ProgramData, $env:USERPROFILE, $env:LOCALAPPDATA)) {
        if (-not $base) { continue }
        foreach ($name in @("anaconda3", "miniconda3", "miniforge3", "mambaforge")) {
            & $add (Join-Path $base "$name\python.exe")
        }
    }
    if ($env:LOCALAPPDATA) {
        $pyOrg = Join-Path $env:LOCALAPPDATA "Programs\Python"
        if (Test-Path -LiteralPath $pyOrg) {
            Get-ChildItem -LiteralPath $pyOrg -Directory -Filter "Python3*" |
                Sort-Object Name -Descending |
                ForEach-Object { & $add (Join-Path $_.FullName "python.exe") }
        }
    }
    return $list
}

function Test-VenvPip {
    # True when .venv exists and pip works in it (a failed earlier setup can leave it without pip).
    if (-not (Test-Path -LiteralPath $VenvPython)) { return $false }
    $ErrorActionPreference = "Continue"
    try { & $VenvPython -m pip --version *> $null } catch { return $false }
    return ($LASTEXITCODE -eq 0)
}

function Invoke-Setup {
    if (Test-VenvPip) {
        Write-Host "Using the existing virtual environment: $VenvPython"
    } else {
        $base = $null
        foreach ($exe in (Get-Candidates)) {
            if ($exe -ieq $VenvPython) { continue }
            $probe = Test-Python $exe
            if ($probe.Code -eq 0 -or $probe.Code -eq 3) { $base = $exe; break }
        }
        if (-not $base) {
            Write-Host "No Python 3.10 or newer was found. Install Python from https://www.python.org/downloads/" -ForegroundColor Red
            Write-Host "(tick 'Add python.exe to PATH'), or pass one with -Python C:\path\to\python.exe, then run -Setup again."
            exit 1
        }
        Write-Host "Creating .venv with $base ..."
        # --clear rebuilds a broken .venv left by an interrupted setup.
        & $base -m venv --clear (Join-Path $Repo ".venv")
        if ($LASTEXITCODE -ne 0) {
            Write-Host "Could not create .venv (see the messages above). If the error mentions a long path," -ForegroundColor Red
            Write-Host "move the repository to a shorter folder, for example C:\src\gesla-explorer." -ForegroundColor Red
            exit 1
        }
    }
    Write-Host "Installing the requirements (this can take a few minutes the first time) ..."
    & $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $Repo "requirements.txt")
    if ($LASTEXITCODE -ne 0) { Write-Host "Installing the requirements failed (see the messages above)." -ForegroundColor Red; exit 1 }
    $script:Python = $VenvPython
}

if ($Setup) { Invoke-Setup }

$chosen = $null
$report = New-Object System.Collections.Generic.List[string]
foreach ($exe in (Get-Candidates)) {
    $probe = Test-Python $exe
    switch ($probe.Code) {
        0       { $chosen = $exe }
        2       { $report.Add("  $exe`n      Python is older than 3.10") }
        3       { $report.Add("  $exe`n      missing packages: $($probe.Missing)") }
        default { $report.Add("  $exe`n      not a working Python (for example the Microsoft Store shortcut)") }
    }
    if ($chosen) { break }
}

if (-not $chosen) {
    Write-Host ""
    Write-Host "No Python with the packages GESLA Explorer needs ($($Required -join ', ')) was found." -ForegroundColor Red
    if ($report.Count -gt 0) {
        Write-Host "Interpreters checked:"
        $report | ForEach-Object { Write-Host $_ }
    }
    Write-Host ""
    Write-Host "Fix it in one of these ways:"
    Write-Host "  - Run once with -Setup to create .venv and install the requirements:"
    Write-Host "        .\scripts\run_local.ps1 -Setup"
    Write-Host "  - Point to an interpreter that already has the packages:"
    Write-Host "        .\scripts\run_local.ps1 -Python C:\path\to\python.exe"
    Write-Host "  - Install the packages into your own Python:"
    Write-Host "        <python> -m pip install -r requirements.txt"
    exit 1
}

Write-Host "Using Python: $chosen"
$srcPath = Join-Path $Repo "src"
if ($env:PYTHONPATH) { $env:PYTHONPATH = $srcPath + [IO.Path]::PathSeparator + $env:PYTHONPATH }
else { $env:PYTHONPATH = $srcPath }
$env:GESLA_PORT = "$Port"

$cliArgs = @("-m", "gesla_explorer", "serve")
if (-not $NoBrowser) { $cliArgs += "--open-browser" }

Push-Location -LiteralPath $Repo
try {
    & $chosen @cliArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
