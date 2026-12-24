"""Portable audit of the strict local link snapshot boundary, not Swift execution."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CORE=ROOT/"ios/CourtPublicCore/Sources/CourtPublicCore/PublicCaseLink.swift"

def test_snapshot_envelope_only_ordered_canonical_links_and_version():
    source=CORE.read_text()
    envelope=source.split("private struct LocalSnapshot:Codable",1)[1].split("public func exportSnapshot",1)[0]
    assert set(line.strip() for line in envelope.splitlines() if line.strip().startswith("let "))=={"let version:Int","let links:[String]"}
    assert "LocalSnapshot(version:1,links:links)" in source
    assert "guard snapshot.version==1" in source
    assert "PublicCaseLink.canonical(link)==link,seen.insert(link).inserted" in source
    assert "encoder.outputFormatting=[.sortedKeys,.withoutEscapingSlashes]" in source
    assert "guard size<=maxSnapshotBytes-extra" in source
    assert "guard bytes.count<=maxSnapshotBytes" in source
    assert "maxSnapshotBytes=32*1024*1024" in source
    assert "links.count<" not in source
    for forbidden in ("URLSession","URLRequest","UserDefaults","FileManager","Keychain","openURL(","Data(contentsOf:","write(to:"):
        assert forbidden not in source

def test_restore_commits_once_only_after_exact_canonical_validation():
    source=CORE.read_text()
    restore=source.split("public mutating func restoreSnapshot(",1)[1].split("private static func encodeSnapshot(",1)[0]
    assert "guard confirmed else { throw SnapshotError.confirmationRequired }" in restore
    assert "guard data.count<=Self.maxSnapshotBytes" in restore
    assert "JSONDecoder().decode(LocalSnapshot.self,from:data)" in restore
    assert "guard try Self.encodeSnapshot(decoded)==data else { throw SnapshotError.invalid }" in restore
    validate=restore.index("guard try Self.encodeSnapshot(decoded)==data")
    assign=restore.index("links=decoded.links")
    revise=restore.index("revision=UUID()")
    assert validate<assign<revise
    assert restore.count("links=")==1 and restore.count("revision=UUID()")==1
    suite=(ROOT/"ios/CourtPublicCore/Tests/CourtPublicCoreTests/PublicHelpersTests.swift").read_text()
    assert "testLocalSnapshotExactRoundTripAndRestorationInvalidatesPreview" in suite
    assert "testLocalSnapshotMalformedUnknownDuplicateAndDeclinedRestoreAreAtomic" in suite
