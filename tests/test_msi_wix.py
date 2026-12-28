"""The MSI tool cache must respect the WiX version selected for this build."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "win32" and not shutil.which("pwsh"), reason="needs PowerShell")
def test_wix_cache_follows_the_requested_version(tmp_path):
    script = Path(__file__).resolve().parents[1] / "clients/windows/packaging/build-msi.ps1"
    build = script.read_text(encoding="utf-8")
    # Run just the tool selection. The fake installer records the version
    # as plain text instead of downloading or executing any binaries.
    setup = build[build.index('Write-Host "4/4 MSI') : build.index("$Msi = ")]
    old = tmp_path / "tools/wix.exe"
    old.parent.mkdir()
    old.write_text("previous", encoding="ascii")
    command = (
        r"""
        $ErrorActionPreference = 'Stop'
        $Out = (Get-Location).Path
        $global:installed = @()
        function dotnet {
            $dir = $args[$args.IndexOf('--tool-path') + 1]
            $version = $args[$args.IndexOf('--version') + 1]
            $global:installed += $version
            [IO.Directory]::CreateDirectory($dir) | Out-Null
            [IO.File]::WriteAllText((Join-Path $dir 'wix.exe'), $version)
            $global:LASTEXITCODE = 0
        }
        foreach ($WixVersion in '5.0.2', '5.0.3', '5.0.2') {
        """
        + setup
        + r"""
            if ([IO.File]::ReadAllText((Join-Path $Tools 'wix.exe')) -ne $WixVersion) {
                throw "wrong tool for WiX $WixVersion"
            }
        }
        if (($installed -join ',') -ne '5.0.2,5.0.3') { throw 'expected one install per version' }
        """
    )
    subprocess.run(
        [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
    assert old.read_text(encoding="ascii") == "previous"


@pytest.mark.skipif(sys.platform != "win32", reason="uses a Windows directory junction")
@pytest.mark.parametrize("fail", [False, True])
def test_wix_reads_a_long_stage_through_a_temporary_short_path(tmp_path, fail):
    script = Path(__file__).resolve().parents[1] / "clients/windows/packaging/build-msi.ps1"
    build = script.read_text(encoding="utf-8")
    link = build[build.index("Push-Location -LiteralPath $Out") : build.index("$Hash = (Get-FileHash")]
    stage = tmp_path / ("s" * max(20, 205 - len(str(tmp_path))))
    stage.mkdir()
    payload = stage / ("p" * 65)
    payload.write_text("payload", encoding="ascii")
    assert len(str(payload)) >= 260
    command = (
        r"""
        $ErrorActionPreference = 'Stop'
        $env:TMP = $env:TEMP = $Out = $Here = $Root = (Get-Location).Path
        $Stage = (Get-ChildItem -Directory)[0].FullName
        $Wix = 'Test-GliderWix'
        $HostPython = 'Test-GliderTables'
        $failed = $false
        function Test-GliderTables { $global:LASTEXITCODE = 0 }
        function Test-GliderWix {
            $global:LASTEXITCODE = 0
            if ($args[0] -ne 'build') { return }
            $global:seen = ($args -like 'StageDir=*')[0].Substring(9)
            $file = Join-Path $seen ('p' * 65)
            if ($file.Length -ge 260 -or [IO.File]::ReadAllText($file) -ne 'payload') { throw 'bad source' }
            if ($fail) { $global:LASTEXITCODE = 1 }
        }
        """
        + "$fail = $"
        + str(fail).lower()
        + "\ntry {\n"
        + link
        + r"""
        } catch {
            if ($_.Exception.Message -ne 'wix build failed') { throw }
            $failed = $true
        }
        if ($failed -ne $fail) { throw 'wrong build result' }
        if (-not $seen -or (Test-Path -LiteralPath $seen)) { throw 'temporary junction leaked' }
        """
    )
    subprocess.run(
        [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )
    assert payload.read_text(encoding="ascii") == "payload"
