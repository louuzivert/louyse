# API local na porta padrao 8010 (evita conflito WinError 10013 em 8000 e alinha ao smoke_test_api).
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload --reload-dir app
