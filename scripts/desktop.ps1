# Power BI Desktop's local engine, for desktop.py (runs under Windows PowerShell 5.1, called from WSL).
#   desktop.ps1 list            -> JSON [{file, port}] for every open Desktop window
#   desktop.ps1 query <port>    -> DAX on stdin; JSON {ok, rows} or {ok: false, error}
# Read-only: it only lists processes and runs the DAX query it is given.
param([string]$Mode, [int]$Port)
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding $false  # PowerShell 5.1 defaults to the OEM code page
[Console]::InputEncoding = $utf8; [Console]::OutputEncoding = $utf8

if ($Mode -eq 'list') {
    $procs = Get-CimInstance Win32_Process -Filter "Name='PBIDesktop.exe' or Name='msmdsrv.exe'"
    $out = @()
    foreach ($pbi in $procs | Where-Object Name -eq 'PBIDesktop.exe') {
        $file = if ($pbi.CommandLine -match '"[^"]+"\s+"([^"]+)"') { $Matches[1] } else { '' }
        foreach ($srv in $procs | Where-Object { $_.Name -eq 'msmdsrv.exe' -and $_.ParentProcessId -eq $pbi.ProcessId }) {
            if ($srv.CommandLine -match '-s\s+"([^"]+)"') {
                $pf = Join-Path $Matches[1] 'msmdsrv.port.txt'
                if (Test-Path $pf) { $out += @{ file = $file; port = [int]((Get-Content $pf -Raw) -replace '\D', '') } }
            }
        }
    }
    ConvertTo-Json -InputObject @($out) -Compress
    exit 0
}

try {
    $dax = [Console]::In.ReadToEnd()
    $dir = Split-Path (Get-Process msmdsrv | Select-Object -First 1).Path
    [void][Reflection.Assembly]::LoadFrom((Join-Path $dir 'Microsoft.PowerBI.AdomdClient.dll'))
    $c = New-Object Microsoft.AnalysisServices.AdomdClient.AdomdConnection("Data Source=localhost:$Port")
    $c.Open()
    $cmd = $c.CreateCommand(); $cmd.CommandText = $dax
    $r = $cmd.ExecuteReader(); $rows = @()
    while ($r.Read() -and $rows.Count -lt 5000) {
        $row = @{}
        for ($i = 0; $i -lt $r.FieldCount; $i++) {
            $v = $r.GetValue($i)
            if ($v -is [DBNull]) { $v = $null } elseif ($v -is [datetime]) { $v = $v.ToString('s') }
            $row[$r.GetName($i)] = $v
        }
        $rows += $row
    }
    $c.Close()
    ConvertTo-Json -InputObject @{ ok = $true; rows = @($rows) } -Depth 4 -Compress
} catch {
    ConvertTo-Json -InputObject @{ ok = $false; error = $_.Exception.GetBaseException().Message } -Compress
}
