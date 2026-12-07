# Spike: checking DAX on a local .pbip through Power BI Desktop (2026-12-07): it works

- Desktop (Store app 2.160) starts one `msmdsrv.exe` per open window, as a child of `PBIDesktop.exe`, with
  `-s "<...>\AnalysisServicesWorkspaces\AnalysisServicesWorkspace_<id>\Data"`; the port is in `Data\msmdsrv.port.txt`.
  Store app path: `%USERPROFILE%\Microsoft\Power BI Desktop Store App\AnalysisServicesWorkspaces`.
- Client: Desktop ships `Microsoft.PowerBI.AdomdClient.dll` next to `msmdsrv.exe`. Windows PowerShell 5.1 can load it
  with `[Reflection.Assembly]::LoadFrom` (`Add-Type -Path` fails with ReflectionTypeLoadException).
  Namespace is still `Microsoft.AnalysisServices.AdomdClient`; connection string `Data Source=localhost:<port>`.
- WSL calls `powershell.exe -File scripts/desktop.ps1`, DAX on stdin (argv mangles quotes).
- Which window has which file: the PBIDesktop command line names the file it was started with; File > Open in the same
  window does not change it, so `desktop.port_for` also requires the engine's tables (`INFO.TABLES()`) to include the
  project's tables.
- Live result on the Copilot Power BI copy: card and top-5 bar OK, made-up function `ERROR: Failed to resolve name
  'Nope'`, the original project (not open) NOT CHECKED.
- Limits: Windows + Desktop only; each query starts PowerShell (about 1-2 s); no Desktop open means NOT CHECKED.
