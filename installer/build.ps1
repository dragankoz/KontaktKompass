# Builds installer\output\KontaktKompass-Setup-<version>.exe on Windows. Needs the .NET 11 SDK, Visual Studio or its Build
# Tools with C++ (for Microsoft's redistributable runtime files), Inno Setup 6.3 or later and Git.
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$repo = Split-Path $PSScriptRoot -Parent
$payload = "$PSScriptRoot\payload"
Set-Location $repo
if (Test-Path $payload) { Remove-Item $payload -Recurse -Force }

# The program, with .NET inside
dotnet publish KontaktKompass.csproj -c Release -r win-x64 --self-contained -p:DebugType=none -o $payload
if ($LASTEXITCODE) { throw "dotnet publish failed" }
Get-ChildItem $payload -Recurse -Include *.lib, *.pdb | Remove-Item
"This file marks an installed copy; see Installed.cs." | Set-Content "$payload\installed.txt"
(Get-Content installer\THIRD-PARTY.txt -Raw).Replace("{COMMIT}", (git rev-parse HEAD)) | Set-Content "$payload\THIRD-PARTY.txt"

# The scripts that load a sound into Live, only those in git, and a Python for them (python.org's own package, from NuGet)
New-Item -ItemType Directory "$payload\loader" | Out-Null
git ls-files -- loader/*.py | ForEach-Object { Copy-Item $_ "$payload\loader" }
$version = "3.14.11"
$tmp = Join-Path ([IO.Path]::GetTempPath()) "kontaktkompass-python-$version"
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
$zip = "$tmp.zip"
for ($try = 1; ; $try++) {
    try { Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/python/$version/python.$version.nupkg" -OutFile $zip -UseBasicParsing; break }
    catch { if ($try -eq 4) { throw }; Start-Sleep (10 * $try) }  # a dropped connection now and then
}
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne "8a4fa1ea5416120d30b6488ac4757cd0ccca3f132e3b7da22d696ccad30090ae") { throw "Python: unexpected checksum" }
Expand-Archive $zip $tmp -Force
Copy-Item "$tmp\tools" "$payload\python" -Recurse
foreach ($part in "include", "libs", "Scripts", "Lib\site-packages", "Lib\ensurepip", "Lib\pydoc_data", "Lib\venv", "Lib\idlelib", "Lib\turtledemo", "Lib\test") {
    if (Test-Path "$payload\python\$part") { Remove-Item "$payload\python\$part" -Recurse -Force }
}

# Microsoft's C++ runtime next to the program (allowed by the Visual Studio licence); ONNX Runtime needs it
$vs = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -property installationPath
$crt = Get-ChildItem "$vs\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT" -Directory | Sort-Object { [version]$_.Parent.Parent.Name } | Select-Object -Last 1
if (-not $crt) { throw "Visual C++ redistributable files not found in $vs" }
Copy-Item "$($crt.FullName)\*.dll" $payload

$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc /Qp "$PSScriptRoot\KontaktKompass.iss"
if ($LASTEXITCODE) { throw "Inno Setup failed" }
Get-ChildItem "$PSScriptRoot\output"
