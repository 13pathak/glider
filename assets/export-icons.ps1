# Regenerate the committed PNG and Windows icon from the single SVG path.
# Run on Windows with PowerShell. Normal app builds need no graphics tools.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
[xml]$svg = Get-Content -LiteralPath "$PSScriptRoot/glider.svg" -Raw
$shape = [Windows.Media.Geometry]::Parse($svg.svg.path.d)
$brush = [Windows.Media.BrushConverter]::new().ConvertFromString($svg.svg.path.fill)

function Render-Swift([int]$size) {
    $visual = [Windows.Media.DrawingVisual]::new()
    $dc = $visual.RenderOpen()
    $scale = $size / [double]$svg.svg.width
    $dc.PushTransform([Windows.Media.ScaleTransform]::new($scale, $scale))
    $dc.DrawGeometry($brush, $null, $shape)
    $dc.Close()
    $bitmap = [Windows.Media.Imaging.RenderTargetBitmap]::new($size, $size, 96, 96, 'Pbgra32')
    $bitmap.Render($visual)
    $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($bitmap))
    $stream = [IO.MemoryStream]::new()
    $encoder.Save($stream)
    return ,$stream.ToArray()
}

[IO.File]::WriteAllBytes("$PSScriptRoot/glider.png", (Render-Swift 1024))
$sizes = 16, 20, 24, 32, 40, 48, 64, 96, 128, 256
$stream = [IO.MemoryStream]::new()
$writer = [IO.BinaryWriter]::new($stream)
$writer.Write([uint16]0)
$writer.Write([uint16]1)
$writer.Write([uint16]$sizes.Count)
# Reserve the directory, then write each PNG and fill in its directory entry.
$offset = 6 + 16 * $sizes.Count
foreach ($size in $sizes) {
    $png = Render-Swift $size
    $writer.Write([byte]($size % 256)) # ICO uses zero for 256 pixels
    $writer.Write([byte]($size % 256))
    $writer.Write([uint16]0)
    $writer.Write([uint16]1)
    $writer.Write([uint16]32)
    $writer.Write([uint32]$png.Length)
    $writer.Write([uint32]$offset)
    $next = $stream.Position
    $stream.Position = $offset
    $writer.Write($png)
    $offset = $stream.Position
    $stream.Position = $next
}
[IO.File]::WriteAllBytes("$PSScriptRoot/glider.ico", $stream.ToArray())
$writer.Dispose()
