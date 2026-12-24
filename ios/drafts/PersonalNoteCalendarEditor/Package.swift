// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "PersonalNoteCalendarEditorDraft",
    platforms: [.iOS(.v17)],
    products: [.library(name: "PersonalNoteCalendarEditorDraft", targets: ["PersonalNoteCalendarEditorDraft"])],
    dependencies: [.package(path: "../PersonalNoteCalendar")],
    targets: [
        .target(name: "PersonalNoteCalendarEditorDraft",
                dependencies: [.product(name: "PersonalNoteCalendarDraft", package: "PersonalNoteCalendar")],
                sources: ["PersonalNoteCalendarEditor.swift"])
    ]
)
