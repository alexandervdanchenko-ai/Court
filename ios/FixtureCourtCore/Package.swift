// swift-tools-version: 5.9
import PackageDescription

// Test-only local module. No package dependencies or product CourtCore files.
let package = Package(
    name: "CourtCore",
    platforms: [.iOS(.v16)],
    products: [.library(name: "CourtCore", targets: ["CourtCore"])],
    targets: [.target(name: "CourtCore")]
)
