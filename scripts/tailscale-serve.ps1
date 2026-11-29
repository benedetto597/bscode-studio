# Exposes the local panel (127.0.0.1:8765) to the tailnet over HTTPS via tailscale serve.
[CmdletBinding()]
param([int]$Port = 8765)

$ErrorActionPreference = 'Stop'
& tailscale serve --bg --https=443 "http://127.0.0.1:$Port"
if ($LASTEXITCODE -ne 0) { throw "tailscale serve failed (exit $LASTEXITCODE)" }

$status = & tailscale status --json | ConvertFrom-Json
$dns = $status.Self.DNSName.TrimEnd('.')
Write-Host "Panel URL: https://$dns"
