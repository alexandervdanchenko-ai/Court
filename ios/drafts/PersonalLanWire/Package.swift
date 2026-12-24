// swift-tools-version:5.9
import PackageDescription

// Deliberately separate from CourtMobileCommercial, CourtMobile and CourtCore.
let package = Package(
    name: "PersonalLanWireDraft",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "PersonalLanWireDraft", targets: ["PersonalLanWireDraft"])],
    dependencies: [.package(path: "../../CourtPublicCore")],
    targets: [
        .target(name: "PersonalLanWireDraft", dependencies: [.product(name: "CourtPublicCore", package: "CourtPublicCore")], sources: ["EphemeralLanWire.swift", "EphemeralLanPublicCardPresentation.swift", "EphemeralLanRequestFlow.swift"]),
        .testTarget(name: "PersonalLanWireTests", dependencies: ["PersonalLanWireDraft"], resources: [.copy("Fixtures")]),
    ]
)
