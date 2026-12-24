// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "PersonalNoteCalendarDraft",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [.library(name: "PersonalNoteCalendarDraft", targets: ["PersonalNoteCalendarDraft"])],
    targets: [
        .target(name: "PersonalNoteCalendarDraft", sources: ["PersonalNoteCalendarIntent.swift"]),
        .testTarget(name: "PersonalNoteCalendarTests", dependencies: ["PersonalNoteCalendarDraft"]),
    ]
)
