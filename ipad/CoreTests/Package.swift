// swift-tools-version: 5.9
// Tests of the iPad app's file rules (ipad/GMScreen/Core), without the app: run ipad/CoreTests/run.sh.
import PackageDescription

let package = Package(
    name: "GMSCore",
    platforms: [.macOS(.v13)],
    targets: [
        .target(name: "GMSCore"),               // run.sh copies ipad/GMScreen/Core here
        .testTarget(name: "GMSCoreTests", dependencies: ["GMSCore"]),
    ]
)
