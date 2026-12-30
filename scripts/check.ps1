<#
.SYNOPSIS
    Runs every backend and frontend check. Exits with 1 if any check fails.
.DESCRIPTION
    Light checks run in parallel. The frontend type check and build run afterwards,
    one at a time, because both write to .next and the build needs a lot of memory.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$npm = (Get-Command npm.cmd).Source

if (-not (Test-Path $python)) { throw 'Backend is not set up. See "Setup" in README.md.' }
if (-not (Test-Path (Join-Path $frontend 'node_modules'))) { throw 'Frontend is not set up. See "Setup" in README.md.' }

$runner = {
    param($directory, $executable, $arguments)
    Set-Location $directory
    # cmd merges stderr as plain text; PowerShell 5.1 would turn it into error records.
    $output = & cmd.exe /d /c "`"$executable`" $arguments 2>&1"
    [pscustomobject]@{ ExitCode = $LASTEXITCODE; Output = ($output -join "`n") }
}

$light = @(
    @{ Name = 'backend lint';   Dir = $backend;  Exe = $python;   Arguments = '-m ruff check .' }
    @{ Name = 'backend format'; Dir = $backend;  Exe = $python;   Arguments = '-m ruff format --check .' }
    @{ Name = 'backend types';  Dir = $backend;  Exe = $python;   Arguments = '-m mypy' }
    @{ Name = 'backend tests';  Dir = $backend;  Exe = $python;   Arguments = '-m pytest -q' }
    @{ Name = 'frontend lint';  Dir = $frontend; Exe = $npm; Arguments = 'run lint' }
    @{ Name = 'frontend tests'; Dir = $frontend; Exe = $npm; Arguments = 'test' }
)
$heavy = @(
    @{ Name = 'frontend types'; Dir = $frontend; Exe = $npm; Arguments = 'run typecheck' }
    @{ Name = 'frontend build'; Dir = $frontend; Exe = $npm; Arguments = 'run build' }
)
$failed = @()

function Write-CheckResult($name, $result) {
    $passed = $null -ne $result -and $result.ExitCode -eq 0
    $label = if ($passed) { 'PASS' } else { 'FAIL' }
    Write-Output "`n[$label] $name"
    if ($null -ne $result) { Write-Output $result.Output }
    if (-not $passed) { $script:failed += $name }
}

$env:NEXT_TELEMETRY_DISABLED = '1'

$jobs = foreach ($check in $light) {
    Start-Job -Name $check.Name -ScriptBlock $runner -ArgumentList $check.Dir, $check.Exe, $check.Arguments
}
foreach ($job in $jobs) {
    $result = $job | Wait-Job | Receive-Job -ErrorAction Continue
    Write-CheckResult $job.Name $result
    Remove-Job $job
}

$start = Get-Location
try {
    foreach ($check in $heavy) {
        Write-CheckResult $check.Name (& $runner $check.Dir $check.Exe $check.Arguments)
    }
}
finally { Set-Location $start }

if ($failed.Count -gt 0) {
    Write-Output "`nFailed: $($failed -join ', ')"
    exit 1
}
Write-Output "`nAll checks passed."
