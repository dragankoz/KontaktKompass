# Tests C:\work\setup.exe as a user without administrator rights; started by .github/workflows/installers.yml.
$ErrorActionPreference = "Stop"
$local = [Environment]::GetFolderPath("LocalApplicationData")
# The process may still have the variables of the account that started it.
$env:USERPROFILE = [Environment]::GetFolderPath("UserProfile")
$env:LOCALAPPDATA = $local
$env:APPDATA = [Environment]::GetFolderPath("ApplicationData")
$env:TEMP = $env:TMP = "$local\Temp"
$env:PATH = "C:\Windows\System32;C:\Windows;C:\Windows\System32\WindowsPowerShell\v1.0"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
$app = "$local\Programs\KontaktKompass"

$me = New-Object Security.Principal.WindowsPrincipal ([Security.Principal.WindowsIdentity]::GetCurrent())
"user $env:USERPROFILE, in $app"
if ($me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw "this is an administrator" }

function Install {
    $p = Start-Process C:\work\setup.exe "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=C:\work\setup.log" -Wait -PassThru
    if ($p.ExitCode) { Get-Content C:\work\setup.log -Tail 40; throw "installer exit code $($p.ExitCode)" }
}

Install
if (Get-Process KontaktKompass -ErrorAction SilentlyContinue) { throw "the silent installer started the program" }
if (-not (Test-Path "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\KontaktKompass.lnk")) { throw "not in the Start menu" }
cmd /c "`"$app\python\python.exe`" -X utf8 C:\work\installed_test.py `"$app\KontaktKompass.exe`" `"$env:APPDATA\Claude`" `"C:\work\Kontakt 8.exe`" 2>&1"
if ($LASTEXITCODE) { throw "test: exit code $LASTEXITCODE" }

# An update while Claude has the program running
$psi = New-Object Diagnostics.ProcessStartInfo "$app\KontaktKompass.exe", "serve"
$psi.UseShellExecute = $false; $psi.RedirectStandardInput = $true; $psi.RedirectStandardOutput = $true
$claude = [Diagnostics.Process]::Start($psi)
Start-Sleep 3
if ($claude.HasExited) { throw "serve ended by itself" }
Install
if (-not $claude.HasExited) { throw "the old program is still running" }
if (-not (Test-Path "$local\KontaktKompass\kontakt-kompass.db")) { throw "the update lost the index" }

# Uninstall, also while it runs
$claude = [Diagnostics.Process]::Start($psi)
Start-Sleep 3
Start-Process "$app\unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART" -Wait
Start-Sleep 5
foreach ($f in $app, "$local\KontaktKompass", "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\KontaktKompass.lnk") {
    if (Test-Path $f) { Get-ChildItem $f -Recurse | Select-Object -First 20 | ForEach-Object FullName; throw "left behind: $f" }
}
$c = Get-Content "$env:APPDATA\Claude\claude_desktop_config.json" -Raw | ConvertFrom-Json
if ($c.mcpServers.'kontakt-library') { throw "still connected to Claude" }
if ($c.mcpServers.other.command -ne "x") { throw "other settings were lost" }
if (-not (Get-ChildItem $env:TEMP -Recurse -Filter "*Piano.nki")) { throw "the libraries are gone" }
"passed" | Tee-Object C:\work\passed.txt
