// swift-tools-version:5.9
import PackageDescription

// Experimental independent scope. Not linked to CourtMobileCommercial or
// the legacy Store/PhoneMonitor. Native Xcode 26 validation is required.
let package=Package(
    name:"CourtPublicMonitor",
    platforms:[.iOS(.v16),.macOS(.v13)],
    products:[
        .library(name:"CourtPublicMonitor",targets:["CourtPublicMonitor"]),
        .library(name:"CourtLocalRegistryUI",targets:["CourtLocalRegistryUI"])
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
        .target(name:"CourtLocalRegistryUI",dependencies:[
            "CourtPublicMonitor",.product(name:"CourtCore",package:"CourtCore")
        ]),
        .testTarget(name:"CourtPublicMonitorTests",dependencies:["CourtPublicMonitor"])
    ]
)
