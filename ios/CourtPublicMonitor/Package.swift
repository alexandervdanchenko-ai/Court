// swift-tools-version:6.0
import PackageDescription

// Dormant fixture-only library; not linked to any iOS app.
// Pinned SwiftSoup manifest requires Swift tools 6.0. Preserve this
// package's existing Swift 5 source language mode; dependency/native
// compatibility review remains required.
let package=Package(
    name:"CourtPublicMonitor",
    platforms:[.iOS(.v16),.macOS(.v13)],
    products:[
        .library(name:"CourtPublicMonitor",targets:["CourtPublicMonitor"])
    ],
    dependencies:[
        .package(path:"../CourtCore"),
        .package(url:"https://github.com/scinfu/SwiftSoup.git",revision:"55eb40465437a832f1d1c8b633fae1ee4adac5f4")
    ],
    targets:[
        .target(name:"CourtPublicMonitor",dependencies:[
            .product(name:"CourtCore",package:"CourtCore"),
            .product(name:"SwiftSoup",package:"SwiftSoup")
        ]),
        .testTarget(name:"CourtPublicMonitorTests",dependencies:["CourtPublicMonitor"])
    ],
    swiftLanguageModes: [.v5]
)
