param(
    [string]$Assets,
    [string]$Conda = "conda"
)

$ErrorActionPreference = "Stop"
$Project = $PSScriptRoot
$EnvironmentPath = Join-Path $Project ".ssvep-env"
$Python = Join-Path $EnvironmentPath "python.exe"
$PreviousPath = $env:PATH
$PreviousPythonUtf8 = $env:PYTHONUTF8

function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program exited with code $LASTEXITCODE."
    }
}

if ($Assets) {
    $Assets = (Resolve-Path -LiteralPath $Assets).Path
}

Push-Location -LiteralPath $Project
try {
    if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
        if (!(Get-Command $Conda -ErrorAction SilentlyContinue)) {
            throw 'Open an Anaconda PowerShell Prompt, or pass -Conda and the path to conda.exe.'
        }
        Invoke-Checked $Conda @("create", "--yes", "--prefix", $EnvironmentPath,
            "--override-channels", "-c", "conda-forge", "python=3.10", "ffmpeg")
    }

    $env:PATH = "$(Join-Path $EnvironmentPath 'Library\bin');$(Join-Path $EnvironmentPath 'Scripts');$PreviousPath"
    $env:PYTHONUTF8 = "1"
    if ($Assets) {
        Invoke-Checked $Python @("-B", "prepare_ssvep_assets.py", "--install", $Assets)
    } else {
        & $Python -B prepare_ssvep_assets.py
        if ($LASTEXITCODE -ne 0) {
            $Bundle = Join-Path $Project "Live_demo\release\artifacts\ssvep-assets-v1.zip"
            if (!(Test-Path -LiteralPath $Bundle -PathType Leaf)) {
                throw 'Provide ssvep-assets-v1.zip using -Assets.'
            }
            Invoke-Checked $Python @("-B", "prepare_ssvep_assets.py", "--install", $Bundle)
        }
    }
    Invoke-Checked $Python @("-m", "pip", "install", "torch==2.14.0+cu130", "torchvision==0.29.0+cu130",
        "--index-url", "https://download.pytorch.org/whl/cu130")
    Invoke-Checked $Python @("-m", "pip", "install", "-r", "requirements-ssvep-windows.txt")
    Invoke-Checked $Python @("-B", "start_ssvep.py", "--check")
    Write-Host "Ready. Open Start_SSVEP.cmd to launch the dashboard and decoder."
} finally {
    $env:PATH = $PreviousPath
    $env:PYTHONUTF8 = $PreviousPythonUtf8
    Pop-Location
}
