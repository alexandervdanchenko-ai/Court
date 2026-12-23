"""Не даёт connectedAndroidTest пройти с пустым, упавшим или неполным набором Android-тестов."""
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "app" / "build" / "outputs" / "androidTest-results" / "connected"
REQUIRED = {
    "realKeystorePersistsEncryptedPairingAcrossInstances",
    "wrongKeyAndTamperingFailClosed",
    "resetKeepsOnlyTechnicalIdentity",
    "resetRotatesNodeAndIsolatesOutboxPendingProgress",
    "atomicOutboxRestoresSamePacketAndAuthorCounters",
    "atomicProgressRestoresPerAuthorCursorsAndRejectsRollback",
    "atomicEncryptedSnapshotRestoresAcrossInstancesAndRejectsRollback",
    "atomicPendingOverlaySurvivesAckAndRestoresEncrypted",
    "pinnedHttpsPairSucceedsWithoutSan",
    "wrongSpkiPinIsRejectedByRealTlsHandshake",
    "redirectWithPairingCredentialsIsRejected",
    "androidEd25519VerifiesSharedLicenseAndRoleAndRejectsTampering",
    "activationScreenRejectsInvalidCodeWithoutPersistingSecrets",
    "pairedScreenResetRotatesNodeAfterExplicitConfirmation",
    "wifiOnlyPairingDoesNotExposeRelaySyncControl",
}

cases = []
for report in REPORTS.rglob("*.xml"):
    root = ET.parse(report).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    for suite in suites:
        for case in suite.iter("testcase"):
            cases.append(case)
            if case.find("failure") is not None or case.find("error") is not None or case.find("skipped") is not None:
                raise SystemExit(f"Instrumented test did not pass: {case.attrib.get('name', '<unknown>')}")

names = {case.attrib.get("name") for case in cases}
missing = REQUIRED - names
if missing:
    raise SystemExit(f"Missing required Android instrumented tests: {sorted(missing)}")
if len(cases) != len(REQUIRED):
    raise SystemExit(f"Unexpected instrumented test count: {len(cases)}")
print(f"{len(cases)} Android instrumented tests passed")
