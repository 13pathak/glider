<#
.SYNOPSIS
  Build the Microsoft Store package (MSIX) from the files build-msi.ps1 staged.

.DESCRIPTION
  Run build-msi.ps1 first: both installers ship the same client and brain,
  from out\stage. This script
  1. copies that stage without the MSI's .cmd launchers (a Store app starts
     from its own Start menu entry);
  2. draws the tile and taskbar icons from assets\glider.png and indexes them
     (makepri), so Windows picks the right size;
  3. fills the version into AppxManifest.xml;
  4. packs out\Glider-<version>-x64.msix (makeappx, from the Windows SDK).

  The package is not signed. The Store signs it after certification, so upload
  it as it is. Windows does not install it unsigned: check-msix.ps1 signs a
  copy with a throwaway certificate to test it.

.EXAMPLE
  pwsh clients/windows/packaging/build-msix.ps1
#>
param(
  [ValidatePattern('^\d+\.\d+\.\d+$')] [string] $Version = "0.5.0"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Add-Type -AssemblyName System.Drawing

$Here = $PSScriptRoot
$Root = (Resolve-Path -LiteralPath (Join-Path $Here "..\..\..")).Path
$Out = Join-Path $Here "out"
$MsiStage = Join-Path $Out "stage"
$Stage = Join-Path $Out "stage-msix"
. (Join-Path $Here "sdk-tool.ps1")

if (-not (Test-Path -LiteralPath (Join-Path $MsiStage "bin\glider-tray.exe"))) {
  throw "nothing staged in $MsiStage`: run build-msi.ps1 first"
}

# The Store refuses a version whose first number is 0 and keeps the fourth for
# itself. One more on the first number holds for every release and keeps their
# order: 0.4.0 is 1.4.0.0, 0.5.0 is 1.5.0.0 and 1.0.0 is 2.0.0.0.
$Parts = @($Version -split '\.' | ForEach-Object { [int] $_ })
$StoreVersion = "$($Parts[0] + 1).$($Parts[1]).$($Parts[2]).0"

Write-Host "1/4 files"
if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
Copy-Item -LiteralPath $MsiStage -Destination $Stage -Recurse
foreach ($Launcher in @("glider.cmd", "glider-brain.cmd", "bin\glider-brain.cmd")) {
  Remove-Item -LiteralPath (Join-Path $Stage $Launcher)
}

Write-Host "2/4 icons"
# Drawn and indexed in a folder of their own: makepri would list every file of
# the brain as a resource.
$Pri = Join-Path $Out "msix-pri"
if (Test-Path -LiteralPath $Pri) { Remove-Item -LiteralPath $Pri -Recurse -Force }
$Icons = Join-Path $Pri "Assets"
New-Item -ItemType Directory -Force -Path $Icons | Out-Null
$Swift = [Drawing.Image]::FromFile((Join-Path $Root "assets\glider.png"))
# `Fill`: how much of the square the bird takes; the rest is clear.
function Write-Icon([string] $Name, [int] $Size, [double] $Fill) {
  $image = [Drawing.Bitmap]::new($Size, $Size, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
  $canvas = [Drawing.Graphics]::FromImage($image)
  try {
    $canvas.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $canvas.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $side = [float] ($Size * $Fill)
    $at = [float] (($Size - $side) / 2)
    $canvas.DrawImage($Swift, $at, $at, $side, $side)
    $image.Save((Join-Path $Icons $Name), [Drawing.Imaging.ImageFormat]::Png)
  } finally {
    $canvas.Dispose()
    $image.Dispose()
  }
}
try {
  foreach ($Scale in 100, 125, 150, 200, 400) {
    Write-Icon "Square44x44Logo.scale-$Scale.png" ([math]::Round(44 * $Scale / 100)) 0.9
    Write-Icon "Square150x150Logo.scale-$Scale.png" ([math]::Round(150 * $Scale / 100)) 0.6
    Write-Icon "StoreLogo.scale-$Scale.png" ([math]::Round(50 * $Scale / 100)) 0.9
  }
  # The taskbar and the Start menu list: unplated, so no square behind the bird.
  foreach ($Size in 16, 20, 24, 32, 48, 256) {
    foreach ($Form in "", "_altform-unplated", "_altform-lightunplated") {
      Write-Icon "Square44x44Logo.targetsize-$Size$Form.png" $Size 1
    }
  }
} finally {
  $Swift.Dispose()
}

Write-Host "3/4 manifest, version $StoreVersion"
$Manifest = [IO.File]::ReadAllText((Join-Path $Here "AppxManifest.xml")).Replace("{Version}", $StoreVersion)
foreach ($Folder in $Stage, $Pri) {
  [IO.File]::WriteAllText((Join-Path $Folder "AppxManifest.xml"), $Manifest, [Text.UTF8Encoding]::new($false))
}
Copy-Item -LiteralPath $Icons -Destination $Stage -Recurse
$MakePri = Get-SdkTool "makepri.exe"
$Config = Join-Path $Out "priconfig.xml"
& $MakePri createconfig /cf $Config /dq en-US /pv 10.0.0 /o | Out-Null
if ($LASTEXITCODE -ne 0) { throw "makepri createconfig failed" }
# One index in the package, not one resource package per scale.
$Xml = [xml] (Get-Content -LiteralPath $Config -Raw)
$Split = $Xml.SelectSingleNode("//packaging")
if ($Split) { [void] $Split.ParentNode.RemoveChild($Split) }
$Xml.Save($Config)
& $MakePri new /pr $Pri /cf $Config /mn (Join-Path $Pri "AppxManifest.xml") /of (Join-Path $Stage "resources.pri") /o | Out-Null
if ($LASTEXITCODE -ne 0) { throw "makepri new failed" }

Write-Host "4/4 MSIX"
$Msix = Join-Path $Out "Glider-$Version-x64.msix"
$Log = & (Get-SdkTool "makeappx.exe") pack /d $Stage /p $Msix /o /h SHA256
if ($LASTEXITCODE -ne 0) { throw "makeappx failed:`n$($Log -join "`n")" }

Write-Host "built $Msix ($([math]::Round((Get-Item -LiteralPath $Msix).Length / 1MB)) MB)"
Write-Host "sha256 $((Get-FileHash -Algorithm SHA256 -LiteralPath $Msix).Hash)"
Write-Host "Not signed: upload it to Partner Center, or test it with check-msix.ps1"
