<#
.SYNOPSIS
  Install the built Store package, run Glider from it, then remove it.

.DESCRIPTION
  For a throwaway Windows machine (the msi CI job), run as administrator, in
  Windows PowerShell (its Appx commands do not all work in PowerShell 7): it
  trusts a certificate for the length of the check. It signs a copy of the
  package with that certificate (the built file stays unsigned, as the Store
  wants it), installs it and checks, as an installed app:
  - the identity, version and Start menu entry;
  - the tray starts from the Start menu entry, with the package's identity,
    and stays up;
  - glider-windows, by name, starts the bundled brain, captures the screen and
    finishes a dry run with the built-in demo model (no key, no network);
  - a (made-up) key in Windows Credential Manager, where the tray's Settings
    save it, reaches that brain and is not printed;
  - the consent file lands in the user's real ~/.glider, not in a private copy;
  - removing the package takes the entry and the command away.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File clients/windows/packaging/check-msix.ps1 -Msix clients/windows/packaging/out/Glider-0.5.0-x64.msix
#>
param(
  [Parameter(Mandatory = $true)] [string] $Msix
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot "sdk-tool.ps1")
$Me = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $Me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw "run this from a PowerShell window opened with Run as administrator"
}

$Msix = (Resolve-Path -LiteralPath $Msix).Path
Add-Type -AssemblyName System.IO.Compression.FileSystem
$Zip = [IO.Compression.ZipFile]::OpenRead($Msix)
try {
  $Reader = [IO.StreamReader]::new($Zip.GetEntry("AppxManifest.xml").Open())
  $Identity = ([xml] $Reader.ReadToEnd()).Package.Identity
  $Reader.Dispose()
} finally {
  $Zip.Dispose()
}
if (Get-AppxPackage -Name $Identity.Name) { throw "$($Identity.Name) is already installed; this check needs a machine without it" }

# The full name of the package a process runs in; "" for none.
Add-Type -Namespace Glider -Name Package -MemberDefinition @'
[DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
static extern int GetPackageFullName(IntPtr process, ref uint length, System.Text.StringBuilder name);
public static string Of(IntPtr process) {
  uint length = 1024;
  var name = new System.Text.StringBuilder(1024);
  return GetPackageFullName(process, ref length, name) == 0 ? name.ToString() : "";
}
'@

$Work = Join-Path ([IO.Path]::GetTempPath()) ("glider-msix-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $Work | Out-Null
$Cert = $null
$Package = $null
$KeyTarget = "Glider/GEMINI_API_KEY" # saved_key.rs, TARGET
try {
  Write-Host "sign a copy and install it"
  $Cert = New-SelfSignedCertificate -Type Custom -Subject $Identity.Publisher -KeyUsage DigitalSignature `
    -FriendlyName "Glider MSIX check (throwaway)" -CertStoreLocation "Cert:\CurrentUser\My" -NotAfter (Get-Date).AddDays(1) `
    -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
  $CertFile = Join-Path $Work "check.cer"
  Export-Certificate -Cert $Cert -FilePath $CertFile | Out-Null
  Import-Certificate -FilePath $CertFile -CertStoreLocation "Cert:\LocalMachine\TrustedPeople" | Out-Null
  $Signed = Join-Path $Work "signed.msix"
  Copy-Item -LiteralPath $Msix -Destination $Signed
  $Log = & (Get-SdkTool "signtool.exe") sign /fd SHA256 /sha1 $Cert.Thumbprint $Signed
  if ($LASTEXITCODE -ne 0) { throw "signtool failed: $($Log -join ' ')" }
  Add-AppxPackage -Path $Signed

  $Package = Get-AppxPackage -Name $Identity.Name
  if (-not $Package) { throw "the package is not installed" }
  if ($Package.Version -ne $Identity.Version -or $Package.Publisher -cne $Identity.Publisher) {
    throw "installed as $($Package.PackageFullName), expected version $($Identity.Version)"
  }
  $AppId = "$($Package.PackageFamilyName)!Glider"
  $Entry = @(Get-StartApps | Where-Object { $_.AppID -ceq $AppId })
  if ($Entry.Count -ne 1 -or $Entry[0].Name -cne "Glider Voice") { throw "no Start menu entry Glider Voice for $AppId" }
  Write-Host "installed: $($Package.PackageFullName), Start menu: $($Entry[0].Name)"

  Write-Host "the tray, from the Start menu entry"
  Start-Process "shell:AppsFolder\$AppId"
  $Tray = $null
  foreach ($i in 1..30) {
    Start-Sleep -Seconds 1
    $Tray = Get-Process -Name "glider-tray" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($Tray) { break }
  }
  if (-not $Tray) { throw "glider-tray did not start" }
  Start-Sleep -Seconds 5
  if ($Tray.HasExited) { throw "glider-tray closed with $($Tray.ExitCode)" }
  if ([Glider.Package]::Of($Tray.Handle) -cne $Package.PackageFullName) { throw "glider-tray runs outside the package" }
  Stop-Process -InputObject $Tray
  Write-Host "the tray runs inside the package"
  # kept_safety.rs: someone new starts on Never ask, as the Store listing says.
  $Kept = Get-Content -Raw -LiteralPath (Join-Path $env:USERPROFILE ".glider\tray-settings.json") | ConvertFrom-Json
  if ($Kept.safety_check -cne "never_ask") { throw "a new install starts on $($Kept.safety_check)" }

  Write-Host "glider-windows by name: brain, screen, dry run"
  $Alias = Join-Path $env:LOCALAPPDATA "Microsoft\WindowsApps\glider-windows.exe"
  if (-not (Test-Path -LiteralPath $Alias)) { throw "no command alias at $Alias" }
  $Consent = Join-Path $env:USERPROFILE ".glider\client-consent.json"
  if (Test-Path -LiteralPath $Consent) { throw "$Consent exists: this check needs a machine Glider never ran on" }
  $env:GLIDER_PROVIDER = "fake:demo"
  # Windows PowerShell turns a program's stderr into errors, which would stop here.
  $ErrorActionPreference = "Continue"
  $Said = @(& $Alias --text "try the demo" --yes --seconds 90 2>&1 | ForEach-Object { "$_" })
  $Code = $LASTEXITCODE
  $ErrorActionPreference = "Stop"
  $Said | ForEach-Object { Write-Host "  $_" }
  if ($Code -ne 0) { throw "glider-windows ended with $Code" }
  if (-not ($Said -match "Starting the bundled brain")) { throw "glider-windows did not start the bundled brain" }
  if ($Said -match "sent no frame") { throw "the installed app could not capture the screen" }
  if (-not ($Said -match "say: This is a dry run") -or $Said -match "ok=false") { throw "the demo model's dry run failed" }
  if (-not (Test-Path -LiteralPath $Consent)) { throw "the consent was not kept in $Consent" }

  Write-Host "a key saved in Windows Credential Manager reaches the installed app's brain"
  # As the tray's Settings save it. Not a real key, and the brain's Gemini
  # address is a closed port on this machine, so nothing leaves it.
  Remove-Item -Path "env:GLIDER_PROVIDER"
  $env:GLIDER_GEMINI_BASE_URL = "http://127.0.0.1:9"
  & cmdkey.exe "/generic:$KeyTarget" /user:Glider /pass:not-a-real-key | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "cmdkey could not save the test key" }
  $ErrorActionPreference = "Continue"
  $Said = @(& $Alias --text "try the demo" --yes --seconds 10 2>&1 | ForEach-Object { "$_" })
  $ErrorActionPreference = "Stop"
  $Said | ForEach-Object { Write-Host "  $_" }
  if (-not ($Said -match "uses GEMINI_API_KEY, saved in Glider's Settings")) { throw "the brain did not get the saved key" }
  if ($Said -match "not-a-real-key") { throw "the key was printed" }
} finally {
  & cmdkey.exe "/delete:$KeyTarget" | Out-Null
  Remove-Item -Path "env:GLIDER_GEMINI_BASE_URL" -ErrorAction SilentlyContinue
  Remove-Item -Path "env:GLIDER_PROVIDER" -ErrorAction SilentlyContinue
  if ($Package) { Remove-AppxPackage -Package $Package.PackageFullName }
  if ($Cert) {
    Remove-Item -LiteralPath "Cert:\LocalMachine\TrustedPeople\$($Cert.Thumbprint)" -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath "Cert:\CurrentUser\My\$($Cert.Thumbprint)" -ErrorAction SilentlyContinue
  }
  Remove-Item -LiteralPath $Work -Recurse -Force
}
if (Get-AppxPackage -Name $Identity.Name) { throw "the package is still installed after removal" }
if (Test-Path -LiteralPath $Alias) { throw "the glider-windows command is still there after removal" }
Write-Host "Store package check: PASS"
