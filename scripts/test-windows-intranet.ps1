param(
    [Parameter(Mandatory = $true)][string]$InstallDirectory,
    [string]$LogFile = (Join-Path $env:TEMP 'sag-bge-self-check.log')
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$runtime = Join-Path (Resolve-Path -LiteralPath $InstallDirectory).Path 'local-model'
$python = Join-Path $runtime 'python/python.exe'
$adapter = Join-Path $runtime 'local_decision.py'
# A standalone diagnostic archive carries the current adapter next to this script.
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'local_decision.py') -PathType Leaf) {
    $adapter = Join-Path $PSScriptRoot 'local_decision.py'
}
$model = Join-Path $runtime 'bge'
foreach ($file in @($python, $adapter, (Join-Path (Split-Path $adapter -Parent) 'local_reranker.py'), (Join-Path $model 'model.safetensors'))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing offline runtime file: $file" }
}
# Runs synthetic Chinese inference only: no user documents, API key or network.
$previousPreference = $ErrorActionPreference
try {
    # Windows PowerShell 5.1 treats native stderr as ErrorRecord objects.
    $ErrorActionPreference = 'Continue'
    & $python -I -u -X utf8 $adapter --check-runtime --reranker-dir $model 2>&1 |
        Tee-Object -FilePath $LogFile
    $runtimeExitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previousPreference
}
if ($runtimeExitCode -ne 0) {
    throw "BGE self-check failed (exit $runtimeExitCode). Log: $LogFile"
}
Write-Host "BGE offline self-check passed. Log: $LogFile"
$manifest = Join-Path $InstallDirectory 'components/docling-documents/manifest.json'
if (-not (Test-Path -LiteralPath $manifest -PathType Leaf)) {
    Write-Warning 'No bundled Docling document component. Scanned PDFs require importing a complete offline component.'
}
