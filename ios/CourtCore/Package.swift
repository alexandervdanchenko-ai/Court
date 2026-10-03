// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "CourtCore",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "CourtCore", targets: ["CourtCore"])],
    targets: [
        .target(name: "CourtCore"),
        .testTarget(name: "CourtCoreTests", dependencies: ["CourtCore"], resources: [.copy("Fixtures")]),
    ]
)
