// swift-tools-version: 5.9
// Tests of the iPad app's file rules (ipad/GMScreen/Core), without the app: run ipad/CoreTests/run.sh.
import PackageDescription

let package = Package(
    name: "GMSCore",
    platforms: [.macOS(.v13)],
    dependencies: [.package(url: "https://github.com/apple/swift-crypto.git", from: "3.0.0")],   // CryptoKit on Linux
    targets: [
        // run.sh copies ipad/GMScreen/Core here
        .target(name: "GMSCore", dependencies: [
            .product(name: "Crypto", package: "swift-crypto", condition: .when(platforms: [.linux])),
        ]),
        .testTarget(name: "GMSCoreTests", dependencies: ["GMSCore"]),
    ]
)
