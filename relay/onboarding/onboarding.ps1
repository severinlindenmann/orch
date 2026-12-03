# orch relay onboarding (Windows): installs orch if it is missing, then connects this folder to the relay.
# Usage: & ([scriptblock]::Create((irm __RELAY_URL__/onboarding.ps1))) -Workspace ws_xxxxxxxxxx
# It asks for the workspace token (typing stays hidden). Without a console it reads $env:ORCH_RELAY_TOKEN.
# The token is never put on a command line (ORCH-2748: history, the process list); it goes to orch on standard
# input. -Token still works for old texts.
param(
  [Parameter(Mandatory = $true)][string]$Workspace,
  [string]$Token = $env:ORCH_RELAY_TOKEN
)
$ErrorActionPreference = 'Stop'
$RelayUrl = '__RELAY_URL__'
if (-not $Token) {
  $secure = Read-Host -AsSecureString 'Workspace token from your admin (typing stays hidden)'
  $Token = [System.Net.NetworkCredential]::new('', $secure).Password
}
if (-not $Token) {
  Write-Error 'No token given. Run it again and paste the token when asked, or set $env:ORCH_RELAY_TOKEN first.'
  exit 2
}
if (-not (Get-Command orch -ErrorAction SilentlyContinue)) {
  Write-Host 'orch is not installed yet. Installing it...'
  $env:ORCH_REF = '__INSTALL_REF__'
  irm https://raw.githubusercontent.com/severinlindenmann/orch/__INSTALL_REF__/install.ps1 | iex
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
orch addon add relay --yes
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Token | orch relay connect $RelayUrl --workspace $Workspace
