#Requires -Version 5.1
<#
.SYNOPSIS
    Reports process, port, PID, and D: drive data-path status for all native services.
#>

$services = @(
    @{ Name = "PostgreSQL 16"; Proc = "postgres"; Port = 5432;  Data = "D:\rag\data\postgres" },
    @{ Name = "Qdrant";        Proc = "qdrant";   Port = 6333;  Data = "D:\rag\data\qdrant" },
    @{ Name = "Memurai";       Proc = "memurai";  Port = 6379;  Data = "D:\rag\data\redis" },
    @{ Name = "Ollama";        Proc = "ollama";   Port = 11434; Data = "D:\rag\storage\models\ollama" }
)

function Test-PortOpen([int]$Port) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $ar = $c.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $ar.AsyncWaitHandle.WaitOne(400)
        if ($ok -and $c.Connected) { $c.Close(); return $true }
        $c.Close()
        return $false
    } catch { return $false }
}

$rows = foreach ($s in $services) {
    $procs = Get-Process -Name $s.Proc -ErrorAction SilentlyContinue
    $pids = if ($procs) { ($procs.Id -join ",") } else { "-" }
    $memMB = if ($procs) { [math]::Round(($procs | Measure-Object WorkingSet64 -Sum).Sum / 1MB, 1) } else { 0 }
    [PSCustomObject]@{
        Service   = $s.Name
        Port      = $s.Port
        Listening = Test-PortOpen $s.Port
        PIDs      = $pids
        RAM_MB    = $memMB
        DataPath  = $s.Data
        Exists    = Test-Path $s.Data
    }
}
$rows | Format-Table -AutoSize
