import CourtCore
import CoreGraphics
import Foundation
import SwiftUI

// Real exact presentation row, deliberately synthetic non-product DTO and parser.
private struct SyntheticMissingRow: Identifiable {
    let id: String
    let record: PersonalReaderCase
    let agenda: Bool
}

// In-memory normalized sRGB premultiplied RGBA; no image files or uploads.
private struct CanonicalRowImage: Equatable {
    let width: Int
    let height: Int
    let rgba: Data
}

@main
struct SyntheticMissingHearingFixtureApp: App {
    var body: some Scene {
        WindowGroup { SyntheticMissingHearingFixtureRoot() }
    }
}

@MainActor
private struct SyntheticMissingHearingFixtureRoot: View {
    private let reference = Date(timeIntervalSince1970: 0)
    @State private var visualContract = "SYNTHETIC_HEARING_VISUAL_PENDING"
    private let rows = [
        SyntheticMissingRow(id: "empty", record: PersonalReaderCase(
            number: " \t ", court_name: "\u{00a0}", instance: "\n", next_hearing: ""), agenda: false),
        SyntheticMissingRow(id: "whitespace", record: PersonalReaderCase(
            number: "Учебная запись", court_name: "Учебный суд", instance: "", next_hearing: " \t\n\u{00a0}"), agenda: false),
        SyntheticMissingRow(id: "invalid", record: PersonalReaderCase(
            number: "Учебная проверка", court_name: "Учебный суд", instance: " Учебная инстанция ",
            next_hearing: "SYNTHETIC_UNPARSEABLE"), agenda: false),
        SyntheticMissingRow(id: "whitespaceAgenda", record: PersonalReaderCase(
            number: "Учебная запись", court_name: "Учебный суд", instance: "", next_hearing: " \t\n\u{00a0}"), agenda: true)
    ]

    private var exactContract: Bool {
        let empty = PersonalCaseRowDisplay(rows[0].record)
        let whitespace = PersonalCaseRowDisplay(rows[1].record)
        let invalid = PersonalCaseRowDisplay(rows[2].record)
        let agenda = PersonalCaseRowDisplay(rows[3].record)
        return empty.hearingMissing && whitespace.hearingMissing && !invalid.hearingMissing && agenda.hearingMissing &&
            empty.number == "№ не указан" && empty.court == "Суд не указан" && empty.instance == nil &&
            whitespace.number == "№ Учебная запись" && whitespace.court == "Учебный суд" && whitespace.instance == nil &&
            invalid.number == "№ Учебная проверка" && invalid.court == "Учебный суд" && invalid.instance == "Учебная инстанция" &&
            agenda.instance == nil
    }

    // Identical actual rows except the hearing input. Render only after the
    // fixture appears, not while recursively evaluating its SwiftUI body.
    private func renderedRow(hearing: String) -> CanonicalRowImage? {
        let record = PersonalReaderCase(number: "Учебная запись", court_name: "Учебный суд",
                                        instance: "", next_hearing: hearing)
        let row = PersonalCasePresentationRow(c: record, agenda: false, reference: reference)
            .frame(width: 320)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, .large)
            .environment(\.locale, Locale(identifier: "ru_RU"))
            .environment(\.layoutDirection, .leftToRight)
        let renderer = ImageRenderer(content: row)
        renderer.proposedSize = ProposedViewSize(width: 320, height: nil)
        renderer.scale = 2
        guard let image = renderer.cgImage, image.width == 640,
              image.height > 0, image.height <= 4096,
              let colorSpace = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }

        let bytesPerRow = image.width * 4
        var rgba = Data(count: bytesPerRow * image.height)
        let bitmapInfo = CGImageAlphaInfo.premultipliedLast.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        let normalized = rgba.withUnsafeMutableBytes { (bytes: UnsafeMutableRawBufferPointer) -> Bool in
            guard let address = bytes.baseAddress,
                  let context = CGContext(data: address, width: image.width, height: image.height,
                                          bitsPerComponent: 8, bytesPerRow: bytesPerRow,
                                          space: colorSpace, bitmapInfo: bitmapInfo) else { return false }
            context.setBlendMode(.copy)
            context.interpolationQuality = .none
            context.draw(image, in: CGRect(x: 0, y: 0, width: CGFloat(image.width), height: CGFloat(image.height)))
            context.flush()
            return true
        }
        guard normalized, rgba.count == bytesPerRow * image.height, !rgba.isEmpty else { return nil }
        // Reject empty or uniform renders: identity alone must not pass a blank image.
        let hasVisibleVariation = rgba.withUnsafeBytes { (bytes: UnsafeRawBufferPointer) -> Bool in
            let pixels = bytes.bindMemory(to: UInt8.self)
            guard pixels.count >= 8 else { return false }
            var nontransparent = false
            var varied = false
            for offset in stride(from: 0, to: pixels.count, by: 4) {
                if pixels[offset + 3] != 0 { nontransparent = true }
                if pixels[offset] != pixels[0] || pixels[offset + 1] != pixels[1] ||
                    pixels[offset + 2] != pixels[2] || pixels[offset + 3] != pixels[3] { varied = true }
                if nontransparent && varied { return true }
            }
            return false
        }
        guard hasVisibleVariation else { return nil }
        return CanonicalRowImage(width: image.width, height: image.height, rgba: rgba)
    }

    private func visualEquality() -> Bool {
        guard let empty = renderedRow(hearing: ""),
              let whitespace = renderedRow(hearing: " \t\n\u{00a0}"),
              let invalid = renderedRow(hearing: "SYNTHETIC_UNPARSEABLE") else { return false }
        // Exact dimensions and every normalized pixel; negative control must differ.
        return empty == whitespace && invalid.rgba != empty.rgba
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                Text(exactContract ? "SYNTHETIC_HEARING_CONTRACT_PASS" : "SYNTHETIC_HEARING_CONTRACT_FAIL")
                    .accessibilityIdentifier("fixture.hearing.contract")
                Text(visualContract)
                    .accessibilityIdentifier("fixture.hearing.visual")
                ForEach(rows) { item in
                    let display = PersonalCaseRowDisplay(item.record)
                    PersonalCasePresentationRow(c: item.record, agenda: item.agenda, reference: reference)
                        .accessibilityIdentifier("fixture." + item.id + ".row")
                    Text(display.hearingMissing ? "SYNTHETIC_HEARING_MISSING" : "SYNTHETIC_HEARING_NOT_MISSING")
                        .accessibilityIdentifier("fixture." + item.id + ".missing")
                    Text(display.instance ?? "SYNTHETIC_INSTANCE_OMITTED")
                        .accessibilityIdentifier("fixture." + item.id + ".instance")
                    Divider()
                }
            }.padding(12)
        }
        .task { @MainActor in
            visualContract = visualEquality() ? "SYNTHETIC_HEARING_VISUAL_PASS" : "SYNTHETIC_HEARING_VISUAL_FAIL"
        }
    }
}
