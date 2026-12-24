"""The Microsoft Store package: what must match Partner Center, checked on any
OS. The msi CI job builds, installs, runs and removes the real package."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "clients/windows/packaging"
MANIFEST = (PKG / "AppxManifest.xml").read_text(encoding="utf-8")
BUILD = (PKG / "build-msix.ps1").read_text(encoding="utf-8")
CHECK = (PKG / "check-msix.ps1").read_text(encoding="utf-8")
NS = {
    "f": "http://schemas.microsoft.com/appx/manifest/foundation/windows10",
    "uap3": "http://schemas.microsoft.com/appx/manifest/uap/windows10/3",
    "desktop": "http://schemas.microsoft.com/appx/manifest/desktop/windows10",
}


def test_the_identity_is_the_one_partner_center_gave():
    root = ET.fromstring(MANIFEST)
    identity = root.find("f:Identity", NS)
    assert identity.get("Name") == "RamKrishanPathak.GliderVoice"
    assert identity.get("Publisher") == "CN=3C9E90D3-55A8-48DC-80FD-83CAE7935E07"
    assert identity.get("Version") == "{Version}"  # build-msix.ps1 fills it in
    assert root.findtext("f:Properties/f:PublisherDisplayName", namespaces=NS) == "Ram Krishan Pathak"
    assert root.findtext("f:Properties/f:DisplayName", namespaces=NS) == "Glider Voice"


def test_it_starts_the_tray_and_asks_for_no_more_than_glider_uses():
    root = ET.fromstring(MANIFEST)
    apps = root.findall("f:Applications/f:Application", NS)
    assert [a.get("Executable") for a in apps] == ["bin\\glider-tray.exe"]
    alias = root.find(".//desktop:ExecutionAlias", NS)
    assert alias.get("Alias") == "glider-windows.exe"
    assert root.find(".//uap3:Extension", NS).get("Executable") == "bin\\glider-windows.exe"
    assert {c.get("Name") for c in root.find("f:Capabilities", NS)} == {"internetClient", "runFullTrust", "microphone"}


def test_the_store_version_never_starts_with_0():
    # The Store refuses 0.x.y.z and keeps the fourth number for itself.
    assert '"$($Parts[0] + 1).$($Parts[1]).$($Parts[2]).0"' in BUILD


def test_it_builds_the_released_version():
    version = re.search(r'(?m)^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8")).group(1)
    assert re.search(r'\[string\] \$Version = "([^"]+)"', BUILD).group(1) == version
    assert re.findall(r"out/Glider-(\d+\.\d+\.\d+)-x64\.msix", CHECK) == [version]


def test_ci_builds_and_runs_it_after_the_msi():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    steps = ["build-msi.ps1", "check-msi.ps1", "build-msix.ps1", "check-msix.ps1", "glider-store-package"]
    at = [ci.index(s) for s in steps]
    assert at == sorted(at)


def test_the_tray_links_to_the_policy_that_is_in_the_repository():
    tray = (ROOT / "clients/windows/src/tray.rs").read_text(encoding="utf-8")
    assert 'PRIVACY_URL: &str = "https://github.com/13pathak/glider/blob/main/PRIVACY.md"' in tray
    assert (ROOT / "PRIVACY.md").is_file()


def test_the_check_saves_its_key_where_the_tray_does():
    rust = (ROOT / "clients/windows/src/saved_key.rs").read_text(encoding="utf-8")
    target = re.search(r'pub const TARGET: &str = "([^"]+)"', rust).group(1)
    assert f'$KeyTarget = "{target}"' in CHECK
    # What the policy and the check tell people to look for.
    assert f"`{target}`" in (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    assert "saved in Glider's Settings" in CHECK
