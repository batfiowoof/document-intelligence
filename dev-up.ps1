#!/usr/bin/env pwsh
# dev-up.ps1 — bring up the FULL stack WITH auth in one command.
#
#   ./dev-up.ps1
#
# What it does:
#   1. Starts a local Supabase (slimmed: keeps Postgres + GoTrue auth; drops
#      storage/studio/realtime/etc.) — this is the DB + the ES256/JWKS auth that
#      the app verifies against, the same signing path as prod.
#   2. `supabase db reset` — applies supabase/migrations/0001..0005 (and activates
#      the signup trigger that stamps each user's org_id into their JWT).
#   3. Reads the anon key from `supabase status` and bakes it into the frontend.
#   4. `docker compose -f docker-compose.dev-supabase.yml up --build` — backend,
#      worker, frontend, redis, all pointed at the host Supabase (AUTH_REQUIRED).
#
# Ollama still runs on the HOST (for the GPU): `ollama serve` with bge-m3 +
# qwen2.5:3b pulled. Tear everything down with ./dev-down.ps1.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "==> Checking Docker is running..." -ForegroundColor Cyan
docker info *> $null
if ($LASTEXITCODE -ne 0) {
  throw "Docker isn't running. Start Docker Desktop and retry."
}

# Ollama lives on the host (GPU). Warn (don't fail) if it isn't reachable — the
# embedder + LLM are needed for ingestion and answers.
try {
  Invoke-WebRequest -Uri "http://localhost:11434/api/tags" -TimeoutSec 2 -UseBasicParsing *> $null
} catch {
  Write-Warning "Ollama not reachable on :11434. Run 'ollama serve' (with bge-m3 + qwen2.5:3b pulled) or ingestion/answers will fail."
}

Write-Host "==> Starting local Supabase (auth + db; slimmed stack)..." -ForegroundColor Cyan
# Keep only postgres + gotrue (auth) + kong (the :54321 gateway). Drop the rest —
# storage-api/logflare/vector are flaky on Windows, and we use local-disk storage.
npx supabase start -x edge-runtime,imgproxy,logflare,mailpit,postgres-meta,postgrest,realtime,storage-api,studio,supavisor,vector --ignore-health-check
if ($LASTEXITCODE -ne 0) { throw "supabase start failed." }

Write-Host "==> Applying migrations (supabase db reset)..." -ForegroundColor Cyan
npx supabase db reset
if ($LASTEXITCODE -ne 0) { throw "supabase db reset failed." }

Write-Host "==> Reading anon key from supabase status..." -ForegroundColor Cyan
$status = npx supabase status -o env
$anonLine = $status | Select-String -Pattern '^ANON_KEY='
if (-not $anonLine) { throw "Couldn't find ANON_KEY in 'supabase status -o env' output." }
$env:SUPABASE_ANON_KEY = ($anonLine.ToString() -replace '^ANON_KEY=', '' -replace '"', '').Trim()
Write-Host "    anon key: $($env:SUPABASE_ANON_KEY.Substring(0, [Math]::Min(12, $env:SUPABASE_ANON_KEY.Length)))..." -ForegroundColor DarkGray

Write-Host "==> Building + starting app services (AUTH ON)..." -ForegroundColor Cyan
Write-Host "    Frontend: http://localhost:3000   API: http://localhost:8000   Supabase: http://localhost:54321" -ForegroundColor DarkGray
# --remove-orphans clears any container left over from the all-in-one
# docker-compose.yml (same project name), which otherwise corrupts the network.
docker compose -f docker-compose.dev-supabase.yml up --build --remove-orphans
