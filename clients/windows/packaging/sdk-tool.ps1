# Dot-sourced by build-msix.ps1 and check-msix.ps1.
# The newest installed Windows SDK's x64 copy of `Name` (makeappx.exe, ...).
function Get-SdkTool([string] $Name) {
  $Kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
  $Found = @(Get-ChildItem -Path (Join-Path $Kits "10.*\x64\$Name") -ErrorAction SilentlyContinue |
    Sort-Object { [version] $_.Directory.Parent.Name } -Descending)
  if (-not $Found) { throw "$Name not found under $Kits`: install the Windows SDK" }
  $Found[0].FullName
}
