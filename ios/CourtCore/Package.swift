// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "CourtCore",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "CourtCore", targets: ["CourtCore"])],
    // TDLib binary target отсутствует: приложение должна поставлять подписанный framework. SwiftPM tests
    // используют injectable TDLibNativeAPI и не заменяют реальную iOS link/embed/sign проверку.
    dependencies: [.package(path: "../CourtPublicCore")],
    targets: [
        .target(name: "CourtCore", dependencies: [.product(name: "CourtPublicCore", package: "CourtPublicCore")]),
        .testTarget(name: "CourtCoreTests", dependencies: ["CourtCore"], resources: [.copy("Fixtures")]),
    ]
)
