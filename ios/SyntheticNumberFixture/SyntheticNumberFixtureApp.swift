import CourtCore
import CoreGraphics
import Foundation
import SwiftUI

// Separate synthetic-only fixture; no real decoder, reader or user case data.
private struct SyntheticNumberRow: Identifiable {
    let id: String
    let number: String
    let expected: String

    var record: PersonalReaderCase {
        PersonalReaderCase(number: number, court_name: "Учебный суд", instance: "", next_hearing: "")
    }
}

// In-memory normalized sRGB premultiplied RGBA; no image files or uploads.
private struct CanonicalRowImage: Equatable {
    let width: Int
    let height: Int
    let rgba: Data
}

@main
struct SyntheticNumberFixtureApp: App {
    var body: some Scene {
        WindowGroup { SyntheticNumberFixtureRoot() }
    }
}

@MainActor
private struct SyntheticNumberFixtureRoot: View {
    private let reference = Date(timeIntervalSince1970: 0)
    @State private var visualContract = "SYNTHETIC_NUMBER_VISUAL_PENDING"
    private let rows = [
        SyntheticNumberRow(id: "bare", number: " 2-1/2030 ", expected: "№ 2-1/2030"),
        SyntheticNumberRow(id: "prefixed", number: " № 2-1/2030 ", expected: "№ 2-1/2030"),
        SyntheticNumberRow(id: "attached", number: "№2-1/2030", expected: "№ 2-1/2030"),
        SyntheticNumberRow(id: "interior", number: "А № Б", expected: "№ А № Б"),
        SyntheticNumberRow(id: "empty", number: "", expected: "№ не указан"),
        SyntheticNumberRow(id: "whitespace", number: " \t\n\u{00a0}", expected: "№ не указан"),
        SyntheticNumberRow(id: "prefixOnly", number: " № \t ", expected: "№ не указан")
    ]

    private var exactContract: Bool {
        rows.allSatisfy { PersonalCaseRowDisplay($0.record).number == $0.expected }
    }

    // Identical actual rows except the number input. Render only after the
    // fixture appears, not while recursively evaluating its SwiftUI body.
    private func renderedRow(number: String) -> CanonicalRowImage? {
        let record = PersonalReaderCase(number: number, court_name: "Учебный суд",
                                        instance: "", next_hearing: "")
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
        let rendered = rows.compactMap { renderedRow(number: $0.number) }
        guard rendered.count == 7 else { return false }
        let bare = rendered[0], prefixed = rendered[1], attached = rendered[2], interior = rendered[3]
        let empty = rendered[4], whitespace = rendered[5], prefixOnly = rendered[6]
        // Exact actual row pixels must match within each equivalence group.
        // Interior designator remains meaningful; distinct groups must differ.
        return bare == prefixed && bare == attached &&
            empty == whitespace && empty == prefixOnly &&
            interior.rgba != bare.rgba && interior.rgba != empty.rgba && bare.rgba != empty.rgba
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                Text(exactContract ? "SYNTHETIC_NUMBER_CONTRACT_PASS" : "SYNTHETIC_NUMBER_CONTRACT_FAIL")
                    .accessibilityIdentifier("fixture.number.contract")
                Text(visualContract)
                    .accessibilityIdentifier("fixture.number.visual")
                ForEach(rows) { item in
                    let display = PersonalCaseRowDisplay(item.record)
                    PersonalCasePresentationRow(c: item.record, agenda: false, reference: reference)
                        .accessibilityIdentifier("fixture." + item.id + ".row")
                    Text(display.number)
                        .accessibilityIdentifier("fixture." + item.id + ".number")
                    Divider()
                }
            }.padding(12)
        }
        .task { @MainActor in
            visualContract = visualEquality() ? "SYNTHETIC_NUMBER_VISUAL_PASS" : "SYNTHETIC_NUMBER_VISUAL_FAIL"
        }
    }
}
