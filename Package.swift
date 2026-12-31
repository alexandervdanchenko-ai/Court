// swift-tools-version: 5.7
import PackageDescription

let package = Package(
    name: "CourtPersonalPresentationHarness",
    products: [],
    dependencies: [],
    targets: [
        .target(name: "PersonalPresentation"),
        .testTarget(name: "PersonalPresentationTests", dependencies: ["PersonalPresentation"]),
    ]
)
