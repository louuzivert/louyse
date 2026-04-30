# Encerra processos python que estao rodando uvicorn com app.main:app (libera porta 8000/8010).
Set-StrictMode -Version Latest
$ErrorActionPreference = "SilentlyContinue"
$killed = 0
foreach ($p in Get-CimInstance Win32_Process -Filter "Name = 'python.exe'") {
    $cmd = [string]$p.CommandLine
    if ($cmd -match 'uvicorn' -and $cmd -match 'app\.main:app') {
        Stop-Process -Id $p.ProcessId -Force
        $killed++
        Write-Host "Encerrado PID $($p.ProcessId)"
    }
}
if ($killed -eq 0) {
    Write-Host "Nenhum uvicorn app.main encontrado."
} else {
    Write-Host "Total encerrados: $killed"
}
