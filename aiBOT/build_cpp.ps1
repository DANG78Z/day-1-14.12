$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$bin = Join-Path $root "bin"
New-Item -ItemType Directory -Force -Path $bin | Out-Null

& g++ -std=c++17 -O2 -Wall -Wextra -static -s `
    (Join-Path $root "cpp\marketplace_engine.cpp") `
    -o (Join-Path $bin "marketplace_engine.exe")

if ($LASTEXITCODE -ne 0) {
    throw "C++ build failed"
}

$ucrtDir = "C:\Windows\System32\downlevel"
$crtDlls = Get-ChildItem -Path $ucrtDir -Filter "api-ms-win-crt-*.dll" -ErrorAction Stop
if ($crtDlls.Count -eq 0) {
    throw "Windows Universal C Runtime DLLs were not found"
}
Copy-Item -Path $crtDlls.FullName -Destination $bin -Force
$ucrtBase = "C:\Windows\System32\ucrtbase.dll"
if (-not (Test-Path $ucrtBase)) {
    throw "Windows UCRT base DLL was not found"
}
Copy-Item -Path $ucrtBase -Destination $bin -Force

Write-Host "Built: $bin\marketplace_engine.exe"

