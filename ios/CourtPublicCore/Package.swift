// swift-tools-version:5.9
import PackageDescription

// Foundation-only public source identity and wall-clock helpers.
let package = Package(
    name: "CourtPublicCore",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "CourtPublicCore", targets: ["CourtPublicCore"])],
    targets: [
        .target(name: "CourtPublicCore", sources: ["PublicCaseLink.swift", "CourtPublicHearingDate.swift"]),
        .testTarget(name: "CourtPublicCoreTests", dependencies: ["CourtPublicCore"]),
    ]
)
