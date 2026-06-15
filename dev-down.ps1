#!/usr/bin/env pwsh
# dev-down.ps1 — tear down everything started by dev-up.ps1.
#
#   ./dev-down.ps1
#
# Stops the app containers and the local Supabase stack. Pass -Volumes to also
# drop the uploaded-files volume (a clean slate).
param([switch]$Volumes)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "==> Stopping app services..." -ForegroundColor Cyan
if ($Volumes) {
  docker compose -f docker-compose.dev-supabase.yml down --volumes
} else {
  docker compose -f docker-compose.dev-supabase.yml down
}

Write-Host "==> Stopping local Supabase..." -ForegroundColor Cyan
npx supabase stop

Write-Host "Done." -ForegroundColor Green
