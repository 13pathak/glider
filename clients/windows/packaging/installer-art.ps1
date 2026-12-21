# WiX overlays its own text on the left of the banner and right of the dialog.
param(
    [Parameter(Mandatory)][string] $Logo,
    [Parameter(Mandatory)][string] $OutDir
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Drawing

function Write-InstallerBitmap([string]$name, [int]$height, [int]$x, [int]$y, [int]$size) {
    $image = [Drawing.Bitmap]::new(493, $height, [Drawing.Imaging.PixelFormat]::Format24bppRgb)
    $canvas = [Drawing.Graphics]::FromImage($image)
    try {
        $canvas.Clear([Drawing.Color]::White)
        $canvas.InterpolationMode = [Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $canvas.PixelOffsetMode = [Drawing.Drawing2D.PixelOffsetMode]::HighQuality
        $canvas.DrawImage($swift, $x, $y, $size, $size)
        $image.Save((Join-Path $OutDir $name), [Drawing.Imaging.ImageFormat]::Bmp)
    } finally {
        $canvas.Dispose()
        $image.Dispose()
    }
}

$swift = [Drawing.Image]::FromFile($Logo)
try {
    Write-InstallerBitmap "banner.bmp" 58 421 -1 60
    Write-InstallerBitmap "dialog.bmp" 312 13 80 142
} finally {
    $swift.Dispose()
}
