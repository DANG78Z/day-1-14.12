$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$engine = Join-Path $root "bin\marketplace_engine.exe"
if (-not (Test-Path $engine)) {
    throw "The prebuilt C++ engine is missing: $engine"
}

$hasAuthKey = -not [string]::IsNullOrWhiteSpace($env:DANG_AUTH_KEY) -or
    -not [string]::IsNullOrWhiteSpace($env:GIGACHAT_AUTH_KEY)
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*(DANG_AUTH_KEY|GIGACHAT_AUTH_KEY)\s*=\s*(.+?)\s*$' -and
            $Matches[2] -notmatch '^replace_with_' -and
            -not [string]::IsNullOrWhiteSpace($Matches[2])) {
            $hasAuthKey = $true
            break
        }
    }
}

if (-not $hasAuthKey) {
    Write-Host "First-time setup: enter your GigaChat API authorization key."
    $secureKey = Read-Host "GigaChat API key" -AsSecureString
    $keyPointer = [IntPtr]::Zero
    try {
        $keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
        $authKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer)
        if ([string]::IsNullOrWhiteSpace($authKey)) {
            throw "The API key cannot be empty."
        }
        @(
            "# Local settings; this file is excluded from Git."
            "DANG_AUTH_KEY=$authKey"
            "DANG_SCOPE=GIGACHAT_API_PERS"
            "DANG_MODEL=GigaChat-2-Pro"
            "DANG_IMAGE_MODEL=GigaChat-3-Ultra"
        ) | Set-Content -Path $envFile -Encoding UTF8
    }
    finally {
        if ($keyPointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer)
        }
        $authKey = $null
        $secureKey.Dispose()
    }
}

$pythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
if ($pythonLauncher) {
    $python = $pythonLauncher.Source
    $pythonArgs = @("-3")
} else {
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand) {
        $python = $pythonCommand.Source
        $pythonArgs = @()
    }
}

$pythonReady = $false
if ($python) {
    & $python @pythonArgs -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
    $pythonReady = $LASTEXITCODE -eq 0
}

if (-not $pythonReady) {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $winget) {
        throw "Python 3.10+ is required. Install Python or Windows App Installer (winget), then run this command again."
    }
    Write-Host "Installing Python 3.14 for the current Windows user..."
    & $winget.Source install --id Python.Python.3.14 --exact --scope user `
        --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Python installation failed."
    }

    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machinePath;$userPath"
    $pythonLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($pythonLauncher) {
        $python = $pythonLauncher.Source
        $pythonArgs = @("-3")
    } else {
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($pythonCommand) {
            $python = $pythonCommand.Source
            $pythonArgs = @()
        }
    }
    if (-not $python) {
        throw "Python was installed but could not be found. Restart PowerShell and run this command again."
    }
    & $python @pythonArgs -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.10+ could not be found after installation."
    }
}

& $python @pythonArgs (Join-Path $root "app.py")
if ($LASTEXITCODE -ne 0) {
    throw "DANGASSIST stopped with an error."
}

