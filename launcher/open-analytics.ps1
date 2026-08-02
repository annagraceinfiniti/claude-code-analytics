# Open Claude Code Analytics.
#
# Replaces launcher\launch.vbs, which calls a `claude-code-analytics` command
# that is not on PATH, and opens the browser after a fixed 3.5 seconds. On a
# cold start with a large import backlog the server is not listening yet, so
# the browser lands on a connection error.
#
# This script:
#   1. reuses the server if it is already up,
#   2. pulls the Gemini key straight from Secret Manager into the server's
#      environment, never to disk,
#   3. waits until the port actually answers before opening the browser.

$ErrorActionPreference = 'Stop'
$AppDir  = 'C:\Users\annag\claude-code-analytics'
$Url     = 'http://127.0.0.1:8000'
$Project = 'sandbox-lhi-staging'

# GLM (Z.ai), not Gemini. The Gemini key in this project is IP restricted and
# refuses calls from this machine:
#   PERMISSION_DENIED "The provided API key has an IP address restriction"
# The GLM key has no such restriction and was verified working from here on
# 2026-08-02. Z.ai speaks the OpenAI-compatible protocol, which the app already
# supports via OPENAI_BASE_URL + OPENAI_API_KEY.
$Secret   = 'ZAI_API_KEY'
$BaseUrl  = 'https://api.z.ai/api/paas/v4'

# Chrome Canary by preference. Falls back to the system default if it is ever
# uninstalled or moved, so the launcher can never fail just because of a browser.
$Browser = "$env:LOCALAPPDATA\Google\Chrome SxS\Application\chrome.exe"

function Open-Browser($u) {
    if (Test-Path $Browser) {
        # A fresh window, so a stale tab from an earlier run is never reused.
        Start-Process $Browser -ArgumentList "--new-window", $u
    } else {
        Start-Process $u
    }
}

function Test-Up {
    try   { Invoke-WebRequest -Uri $Url -TimeoutSec 3 -UseBasicParsing | Out-Null; return $true }
    catch { return $false }
}

if (Test-Up) {
    Write-Host "Already running. Opening $Url"
    Open-Browser $Url
    exit 0
}

# Key straight from Secret Manager into this process only.
Write-Host "Fetching the GLM key from Secret Manager..."
try {
    $env:CLOUDSDK_AUTH_ACCESS_TOKEN = (gcloud auth application-default print-access-token 2>$null)
    $key = (gcloud secrets versions access latest --secret=$Secret --project=$Project 2>$null)
    Remove-Item Env:\CLOUDSDK_AUTH_ACCESS_TOKEN -ErrorAction SilentlyContinue
} catch { $key = $null }

if ([string]::IsNullOrWhiteSpace($key)) {
    Write-Warning "No key retrieved. The analyser will still open, but the AI"
    Write-Warning "analysis panels will return 500. Everything else works."
} else {
    $env:OPENAI_API_KEY  = $key
    $env:OPENAI_BASE_URL = $BaseUrl
    Write-Host "Key loaded ($($key.Length) chars). It stays in this process only."
    Write-Host "Analysis will run on GLM via $BaseUrl."
    Write-Host "In Analysis, open Model Settings and pick glm-4.6 (or glm-5)."
}
$key = $null

Write-Host "Starting the server..."
Set-Location $AppDir
Start-Process -FilePath "py" `
    -ArgumentList "$AppDir\launcher\run_server.py" `
    -WorkingDirectory $AppDir -WindowStyle Minimized

# Wait for it to actually answer. First run after a gap imports a large backlog
# of sessions, so this can take a couple of minutes.
Write-Host "Waiting for it to come up (first run after a gap can take a while)..."
$deadline = (Get-Date).AddMinutes(5)
while (-not (Test-Up)) {
    if ((Get-Date) -gt $deadline) {
        Write-Warning "Still not answering after 5 minutes. Leave the server"
        Write-Warning "window open; it is probably still importing. Then open $Url"
        Read-Host "Press Enter to close"
        exit 1
    }
    Start-Sleep -Seconds 3
}

Write-Host "Up. Opening $Url"
Start-Process $Url
