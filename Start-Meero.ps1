$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
if (!$env:USE_LLM) { $env:USE_LLM = "false" }
$python = Join-Path $PSScriptRoot "build\win312\Scripts\python.exe"
$gpuPython = Join-Path $PSScriptRoot "build\gpu312\Scripts\python.exe"
if ($env:USE_LLM -eq "true" -and (Test-Path -LiteralPath "$PSScriptRoot\build\gpu312\Lib\site-packages\llama_cpp\__init__.py")) {
    $python = $gpuPython
}
if (!(Test-Path -LiteralPath $python)) {
    throw "Missing build\win312. Follow the Windows setup in docs\WINDOWS.md."
}
if (!$env:VOICE_TTS_PROVIDER) { $env:VOICE_TTS_PROVIDER = "sapi" }
if (!(Test-Path -LiteralPath "frontend\dist\index.html")) {
    Push-Location frontend
    try {
        pnpm.cmd run build
        if ($LASTEXITCODE) { throw "Frontend build failed" }
    } finally { Pop-Location }
}
& $python scripts\capability_check.py --profile desktop --strict
if ($LASTEXITCODE) { throw "Desktop preflight failed. Review the errors above." }
& $python -m backend.desktop_main
exit $LASTEXITCODE
