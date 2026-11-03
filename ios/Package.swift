// swift-tools-version:5.9
// Проект для xtool (сборка и установка приложения на iPhone без Mac и без Xcode: Linux или Windows через WSL).
// Сборка в GitHub Actions по-прежнему идёт через project.yml (XcodeGen); оба способа собирают одни и те же исходники.
import PackageDescription

let package = Package(
    name: "CourtMobile",
    platforms: [.iOS(.v16), .macOS(.v13)],
    products: [
        // xtool собирает приложение из единственной библиотеки пакета; имя совпадает с product в xtool.yml.
        .library(name: "CourtMobile", targets: ["CourtMobile"]),
    ],
    dependencies: [
        .package(path: "CourtCore"),
    ],
    targets: [
        .target(
            name: "CourtMobile",
            dependencies: [.product(name: "CourtCore", package: "CourtCore")],
            path: "CourtMobile/Sources"
        ),
    ]
)
