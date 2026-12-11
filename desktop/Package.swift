// swift-tools-version: 6.2

import PackageDescription

let package = Package(
    name: "ChirpDesktopHost",
    platforms: [.macOS(.v13)],
    products: [
        .library(name: "ChirpDesktopHost", targets: ["ChirpDesktopHost"]),
    ],
    targets: [
        .target(name: "ChirpDesktopHost"),
        .testTarget(
            name: "ChirpDesktopHostTests",
            dependencies: ["ChirpDesktopHost"],
            path: "tests/ChirpDesktopHostTests"
        ),
    ]
)
