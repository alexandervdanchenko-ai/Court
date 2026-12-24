"""Client archive inventories: synthetic names/TOCs, no real executable or key."""
from types import SimpleNamespace

import pytest
from tools.packaging.synthetic_commercial_build import verify_client_artifact_names, verify_client_pyz


@pytest.mark.parametrize("name", [
    "server/admincenter/mobile_status.py", "v/_internal/admincenter/mobile_status.pyc",
    r"v\_internal\SERVER\TESTS\PHONE_LAB.PY", "admincenter.mobile_status",
    "server.admincenter.mobile_status", "server.admincenter", "server.tests.phone_lab",
    "server.keys", "tests.phone_lab", "phone_lab.py", "mobile_status", "tests.test_phone_lab",
    "tests.test_mobile_status", "tests.test_mobile_reader_authority_boundary",
    "v/tests/fixtures/mobile_authority_wire_boundary.json", "v/server/keys/dev_ed25519_private.pem",
    "dev_ed25519_private.pem", "v/_internal/synthetic-update-private.pem", "v/.env",
])
def test_forbid_server_lab_private_artifact_names(name):
    with pytest.raises(ValueError, match="Server, lab or private material"):
        verify_client_artifact_names([name])


def test_allow_actual_shared_client_names():
    verify_client_artifact_names(["courtmon._build", "courtmon.mobile_status", "courtmon.mobile_sync",
                                  "courtmon.license", "PySide6.QtCore", "grpc._server",
                                  "v/_internal/courtmon/inbox_rules.json", "v/manifest.json",
                                  "v/_internal/tools/iphone/wsl-xtool.sh", "v/launcher/CourtMonitor.exe"])


class FakeCArchive:
    def __init__(self, names=(), *, pyz=("PYZ.pyz",), modules=("courtmon._build",)):
        self.toc = {n: (0, 0, 0, 0, "b") for n in names}
        self.toc.update({n: (0, 0, 0, 0, "z") for n in pyz})
        self.modules = modules

    def open_embedded_archive(self, _):
        return SimpleNamespace(toc={n: (0, 0, 0) for n in self.modules})


def test_inspect_pyz_and_outer_toc():
    assert "courtmon._build" in verify_client_pyz(FakeCArchive()).toc
    for archive in (FakeCArchive(names=("server/keys/dev_ed25519_private.pem",)),
                    FakeCArchive(modules=("courtmon._build", "admincenter.mobile_status")),
                    FakeCArchive(modules=("courtmon._build", "server.tests.phone_lab")),
                    FakeCArchive(pyz=()), FakeCArchive(pyz=("PYZ.pyz", "second.pyz")),
                    FakeCArchive(pyz=("hidden.bin",)), FakeCArchive(modules=("courtmon.license",))):
        with pytest.raises(ValueError):
            verify_client_pyz(archive)
