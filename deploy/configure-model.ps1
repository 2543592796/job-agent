[CmdletBinding()]
param(
    [switch]$Server,
    [string]$Root = (Join-Path $env:ProgramData 'CareerAgent'),
    [string]$BaseUrl = 'https://api.deepseek.com',
    [string]$Model = 'deepseek-flash'
)

$ErrorActionPreference = 'Stop'
if ($Server) {
    $secretDirectory = Join-Path $Root 'secrets'
    New-Item -ItemType Directory -Force -Path $secretDirectory | Out-Null
    & icacls.exe $secretDirectory /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-19:(OI)(CI)RX' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the server model configuration directory.' }
    $path = Join-Path $secretDirectory 'model.json'
} else {
    $path = Join-Path (Split-Path -Parent $PSScriptRoot) '.model.local.json'
}
if (-not (Test-Path -LiteralPath $path)) { New-Item -ItemType File -Path $path | Out-Null }
if (-not $Server) {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $path /inheritance:r /grant:r "*${sid}:F" '*S-1-5-18:F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict the local model configuration file.' }
}
$secret = Read-Host 'Model API key (hidden)' -AsSecureString
$key = [pscredential]::new('model', $secret).GetNetworkCredential().Password
if (-not $key.Trim()) { throw 'The API key is empty.' }
@{api_key = $key; base_url = $BaseUrl; model = $Model} | ConvertTo-Json -Compress | Set-Content -LiteralPath $path -Encoding UTF8
Remove-Variable key,secret
Write-Output 'API configuration saved. Restart CareerAgent to load it.'
