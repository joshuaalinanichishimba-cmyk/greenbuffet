<#
  Says why an email (a reset link, a sign-in code) did not arrive.

  .\scripts\email-why.ps1 someone@example.com

  Checks whether this computer is set up to send email, whether the address
  belongs to an active account and is confirmed, and what happened to the
  last emails to it. Prints no password, code or link and changes nothing.
#>
param([Parameter(Mandatory = $true)][string] $Address)
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$py = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { Write-Host 'Run .\scripts\setup.ps1 first.' -ForegroundColor Red; exit 1 }
Push-Location $backend
try { & $py -m app.email_why $Address } finally { Pop-Location }
