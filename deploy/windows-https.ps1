[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9.-]{2,252}$')][string]$SiteAddress,
    [Parameter(Mandatory)][string]$CaddyExe,
    [string]$Root = (Join-Path $env:ProgramData 'CareerAgent'),
    [ValidateRange(1024,65535)][int]$ApiPort = 8000
)

$ErrorActionPreference = 'Stop'
$proxy = Join-Path $Root 'proxy'
$proxyState = Join-Path $proxy 'state'
$config = Join-Path $proxy 'Caddyfile'
$runner = Join-Path $proxy 'run-caddy.ps1'
$taskName = 'CareerAgentHttps'
$caddy = (Resolve-Path -LiteralPath $CaddyExe).Path
New-Item -ItemType Directory -Force -Path $proxyState | Out-Null
& icacls.exe $proxy /grant '*S-1-5-19:(OI)(CI)(RX)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not set Caddy data permissions.' }
& icacls.exe $proxyState /grant '*S-1-5-19:(OI)(CI)(M)' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not set Caddy state permissions.' }
$issuer = ''
$globalConfig = '    skip_install_trust'
$literalIp = $null
if ([Net.IPAddress]::TryParse($SiteAddress, [ref]$literalIp)) {
    $globalConfig += "`n    default_sni $SiteAddress"
    $issuer = @'
    tls {
        issuer acme {
            dir https://acme-v02.api.letsencrypt.org/directory
            profile shortlived
        }
    }
'@
}
@"
{
$globalConfig
}
$SiteAddress {
$issuer
    encode zstd gzip
    request_body {
        max_size 5260000
    }
    header Strict-Transport-Security "max-age=31536000"
    reverse_proxy 127.0.0.1:$ApiPort
}
"@ | Set-Content -LiteralPath $config -Encoding ASCII
& $caddy validate --config $config --adapter caddyfile
if ($LASTEXITCODE -ne 0) { throw 'Caddy rejected the HTTPS configuration.' }
@'
param([string]$Caddy, [string]$Config)
$env:XDG_DATA_HOME = Join-Path $PSScriptRoot 'state\data'
$env:XDG_CONFIG_HOME = Join-Path $PSScriptRoot 'state\config'
& $Caddy run --config $Config --adapter caddyfile 2>> (Join-Path $PSScriptRoot 'state\caddy.log')
exit $LASTEXITCODE
'@ | Set-Content -LiteralPath $runner -Encoding ASCII

if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) { Stop-ScheduledTask -TaskName $taskName }
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File `"$runner`" -Caddy `"$caddy`" -Config `"$config`""
$principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\LOCAL SERVICE' -LogonType ServiceAccount
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([timespan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $taskName -Action $action -Principal $principal -Trigger (New-ScheduledTaskTrigger -AtStartup) -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output "Task started. Verify public HTTPS at https://$SiteAddress/api/health."
