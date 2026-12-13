# Copies the worker settings from your local .env into GitHub Actions secrets for this repository.
# Values go straight from the file to GitHub (gh reads them); nothing is printed. Run it yourself:
#   powershell -ExecutionPolicy Bypass -File scripts\set-github-secrets.ps1
# DATABASE_URL_READONLY is skipped: it belongs to the Vercel dashboard only.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$repo = "prernaarora-design1515/anchorline-capital"
$names = @("ENVIRONMENT","DATABASE_URL","ALPACA_BASE_URL","ALPACA_API_KEY_ID","ALPACA_API_SECRET_KEY","GEMINI_API_KEY",
           "LLM_DAILY_BUDGET_USD","EDGAR_CONTACT_EMAIL","MAIL_TRANSPORT","MAIL_ADDRESS","GMAIL_APP_PASSWORD",
           "REPORT_RECIPIENTS","DRY_RUN","KILL_SWITCH","TRADING_START_DATE")
$tmp = Join-Path $env:TEMP ("al-secrets-" + [guid]::NewGuid() + ".env")
try {
    Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)\s*=' -and $names -contains $Matches[1] } |
        Set-Content -Encoding ascii $tmp
    $found = (Get-Content $tmp | ForEach-Object { ($_ -split '=',2)[0].Trim() })
    $missing = $names | Where-Object { $found -notcontains $_ }
    gh secret set --repo $repo --env-file $tmp
    Write-Host "Set $($found.Count) secrets (names only): $($found -join ', ')"
    if ($missing) { Write-Host "Not in .env (left unset): $($missing -join ', ')" }
} finally { Remove-Item -Force -ErrorAction SilentlyContinue $tmp }
