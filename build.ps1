$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = if (Test-Path '.venv/Scripts/python.exe') { '.venv/Scripts/python.exe' } else { 'python' }
& $python -m PyInstaller --noconfirm --clean FlowForge.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
# Η δοκιμή εκτελείται εκτός του φακέλου πηγαίου κώδικα.
$target = Join-Path ([System.IO.Path]::GetTempPath()) ('flowforge-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $target | Out-Null
try {
    Copy-Item 'dist/FlowForge' (Join-Path $target 'app') -Recurse
    Push-Location $target
    try {
        & './app/FlowForge.exe' --db './smoke.db' demo
        if ($LASTEXITCODE -ne 0) { throw 'EXE demo failed' }
        Write-Host 'EXE demo smoke test passed.'
    } finally { Pop-Location }
} finally { Remove-Item $target -Recurse -Force }
