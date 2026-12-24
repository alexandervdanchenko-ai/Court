"""Portable audit of the additive local manual-import intent, not Swift execution."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CORE=ROOT/"ios/CourtPublicCore/Sources/CourtPublicCore/PublicCaseLink.swift"

def test_preview_is_read_only_minimal_and_redacted():
    source=CORE.read_text()
    preview=source.split("public func previewManualImport(",1)[1].split("public mutating func commitManualImport(",1)[0]
    assert "text.utf8.count<=4*1024*1024" in preview
    assert "PublicCaseLink.fromManualPaste(String(line))" in preview
    assert "known.insert(safe).inserted" in preview and "additions.append(safe)" in preview
    assert "links.append(" not in preview and "revision=UUID()" not in preview
    assert "ManualImportPreview(baseRevision:revision,additions:additions" in preview
    assert "ManualImportPreview(redacted)" in source
    preview_type=source.split("public struct ManualImportPreview:",1)[1].split("public func previewManualImport(",1)[0]
    assert "Codable" not in preview_type
    for forbidden in ("URLSession","URLRequest","UserDefaults","FileManager","Keychain","openURL("):
        assert forbidden not in source

def test_confirmation_rejects_stale_preview_and_existing_callers_remain():
    source=CORE.read_text()
    commit=source.split("public mutating func commitManualImport(",1)[1].split("public mutating func importManual(",1)[0]
    assert "guard confirmed,preview.baseRevision==revision,!preview.report.tooLarge else { return nil }" in commit
    assert "links.append(contentsOf:preview.additions)" in commit and "revision=UUID()" in commit
    assert "links.removeAll" not in commit
    legacy=source.split("public mutating func importManual(",1)[1]
    assert "let preview=previewManualImport(text)" in legacy
    assert "commitManualImport(preview,confirmed:true) ?? preview.report" in legacy
    assert "if links.count != before { revision=UUID() }" in legacy
    suite=(ROOT/"ios/CourtPublicCore/Tests/CourtPublicCoreTests/PublicHelpersTests.swift").read_text()
    assert "testManualImportPreviewCommitsOnlyOnExplicitConfirmation" in suite
    assert "testManualImportPreviewInvalidatedByInterveningChangeEvenABA" in suite
