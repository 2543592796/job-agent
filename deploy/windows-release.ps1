[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{40}$')][string]$Version,
    [Parameter(Mandatory)][string]$Archive,
    [string]$PythonExe,
    [string]$Root = (Join-Path $env:ProgramData 'CareerAgent'),
    [ValidateRange(1024,65535)][int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$taskName = 'CareerAgentApi'
$releases = Join-Path $Root 'releases'
$state = Join-Path $Root 'state'
$data = Join-Path $Root 'authorized'
$release = Join-Path $releases $Version
$health = "http://127.0.0.1:$Port/api/health"

function Grant-LocalService([string]$Directory, [string]$Rights) {
    & icacls.exe $Directory /grant "*S-1-5-19:(OI)(CI)($Rights)" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not grant LocalService access to $Directory" }
}

function Wait-Ready([string]$Expected) {
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        try {
            $response = Invoke-RestMethod -UseBasicParsing -Uri $health -TimeoutSec 3
            $page = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Port/" -TimeoutSec 3
            if ($response.version -eq $Expected -and $page.StatusCode -eq 200) { return }
        } catch [System.Net.WebException] {}
        Start-Sleep -Seconds 2
    }
    throw "Version $Expected failed readiness checks. See $state."
}

if (-not $PythonExe) {
    $PythonExe = @('C:\Program Files\Python313\python.exe', 'C:\Program Files\Python312\python.exe') |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $PythonExe -or -not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw "Install Python 3.12 or 3.13 for all users, or pass -PythonExe." }
if (-not (Test-Path -LiteralPath $Archive -PathType Leaf)) { throw "Release archive not found." }
New-Item -ItemType Directory -Force -Path $releases,$state,$data | Out-Null
$lock = [IO.File]::Open((Join-Path $Root 'release.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    Grant-LocalService $releases 'RX'
    Grant-LocalService $state 'M'
    Grant-LocalService $data 'RX'
    $python = Join-Path $release 'venv\Scripts\python.exe'
    $entry = Join-Path $release 'run-api.ps1'
    if (-not (Test-Path -LiteralPath $entry)) {
        Expand-Archive -LiteralPath $Archive -DestinationPath $release -Force
        if (-not (Test-Path -LiteralPath (Join-Path $release 'frontend\dist\index.html'))) { throw 'Frontend dist is missing.' }
        & $PythonExe -m venv (Join-Path $release 'venv')
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python virtual environment.' }
        & $python -m pip install --disable-pip-version-check -r (Join-Path $release 'backend\requirements.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Could not install Python dependencies.' }
        @'
param([string]$State, [string]$Data, [string]$Version, [int]$Port)
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:APP_VERSION = $Version
$env:AGENT_DB = Join-Path $State 'sessions.sqlite'
$env:SECURE_COOKIE = '1'
$jobs = Join-Path $Data 'jobs.json'
if (Test-Path -LiteralPath $jobs) { $env:JOB_DATASET = $jobs }
$modelConfig = Join-Path (Split-Path -Parent $State) 'secrets\model.json'
if (Test-Path -LiteralPath $modelConfig) { $env:LLM_CONFIG_FILE = $modelConfig }
Set-Location -LiteralPath $PSScriptRoot
& (Join-Path $PSScriptRoot 'venv\Scripts\python.exe') -m uvicorn backend.main:app --host 127.0.0.1 --port $Port --limit-concurrency 40 --no-access-log 2>> (Join-Path $State 'api.log')
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $entry -Encoding ASCII
    }

    $previous = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    $previousXml = if ($previous) { Export-ScheduledTask -TaskName $taskName }
    $action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File `"$entry`" -State `"$state`" -Data `"$data`" -Version $Version -Port $Port"
    $principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\LOCAL SERVICE' -LogonType ServiceAccount
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([timespan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    try {
        if ($previous) {
            Stop-ScheduledTask -TaskName $taskName
            for ($i = 0; $i -lt 15 -and (Get-ScheduledTask -TaskName $taskName).State -eq 'Running'; $i++) { Start-Sleep -Seconds 1 }
        }
        Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Trigger $trigger -Settings $settings -Force | Out-Null
        Start-ScheduledTask -TaskName $taskName
        Wait-Ready $Version
        Set-Content -LiteralPath (Join-Path $Root 'current-version.txt') -Value $Version -Encoding ASCII
        Write-Output "Ready: $Version"
    } catch {
        if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        }
        if ($previousXml) {
            Register-ScheduledTask -TaskName $taskName -Xml $previousXml -Force | Out-Null
            Start-ScheduledTask -TaskName $taskName
        }
        throw
    }
} finally { $lock.Dispose() }
