# Start My Job Portal in REAL mode (your main database in job-portal\storage).
# Usage, from anywhere:  & <path to this folder>\start.ps1

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Real mode: make sure no test/demo storage setting is left over in this window.
Remove-Item Env:JOBPORTAL_STORAGE -ErrorAction SilentlyContinue

# Keys: server.py loads job-portal\.env first (values there win). As a fallback, load the key
# saved in Windows with setx if this window doesn't have it yet. Values are never printed.
if (-not $env:ANTHROPIC_API_KEY) {
    $env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable("ANTHROPIC_API_KEY", "User")
}
$envFileHasKey = (Test-Path "$PSScriptRoot\.env") -and (Select-String -Path "$PSScriptRoot\.env" -Pattern '^\s*(export\s+)?ANTHROPIC_API_KEY\s*=\s*\S' -Quiet)
if ($envFileHasKey) { Write-Host "API key found in .env." }
elseif ($env:ANTHROPIC_API_KEY) { Write-Host "API key found in Windows settings." }
else { Write-Host "No API key found: add it to job-portal\.env, or the AI buttons will not work." }

Write-Host "Real mode: your main database. AI actions send your resume to Anthropic."
& "$PSScriptRoot\.venv\Scripts\python.exe" "$PSScriptRoot\server.py"
