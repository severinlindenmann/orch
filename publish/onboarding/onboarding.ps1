# Connects this project to orch-publish. Installs orch first if it is missing.
# Usage: & ([scriptblock]::Create((irm __PUBLISH_URL__/onboarding.ps1))) -Workspace ws_xxx
# It asks for the workspace token (typing stays hidden). Without a console it reads $env:ORCH_PUBLISH_TOKEN.
# The token is never put on a command line (history, the process list); it goes to orch on standard input. -Token
# still works for old texts.
param([Parameter(Mandatory = $true)][string]$Workspace, [string]$Token = $env:ORCH_PUBLISH_TOKEN)
$ErrorActionPreference = "Stop"
if (-not $Token) {
  $secure = Read-Host -AsSecureString 'Workspace token from your admin (typing stays hidden)'
  $Token = [System.Net.NetworkCredential]::new('', $secure).Password
}
if (-not $Token) {
  Write-Error 'No token given. Run it again and paste the token when asked (typing stays hidden).'
  exit 2
}
$Url = "__PUBLISH_URL__"
$InstallUrl = "__INSTALL_URL__"
if (-not (Get-Command orch -ErrorAction SilentlyContinue)) {
  Write-Host "Installing orch ..."
  $env:ORCH_REF = "__INSTALL_REF__"
  & ([scriptblock]::Create((irm ($InstallUrl -replace '\.sh$', '.ps1'))))
  $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
orch addon add publish --yes
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Token | orch publish connect $Url --workspace $Workspace
