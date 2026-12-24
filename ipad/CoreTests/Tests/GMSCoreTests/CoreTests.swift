import XCTest
@testable import GMSCore

/// See ../../run.sh: GMS_GOLDEN is the folder golden.py wrote.
final class CoreTests: XCTestCase {
    var golden: URL!
    var temp: URL!

    override func setUpWithError() throws {
        golden = URL(fileURLWithPath: try XCTUnwrap(ProcessInfo.processInfo.environment["GMS_GOLDEN"], "use run.sh"))
        temp = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileIO.makeFolder(temp)
    }

    override func tearDown() { try? FileManager.default.removeItem(at: temp) }

    private func tables() throws -> JSONObject {
        try XCTUnwrap(JSON(parsing: Data(contentsOf: golden.appendingPathComponent("tables.json"))).object)
    }

    private func strings(_ j: JSON?) -> [String] { (j?.array ?? []).compactMap(\.string) }

    /// A project opened as "zo_ana_lopez" at the fixed time golden.py uses.
    private func open(_ root: URL, user: String = "zo_ana_lopez") throws -> Project {
        var p = try Project(opening: root)
        p.userID = user
        p.clock = { Date(timeIntervalSince1970: 1_798_136_425) }        // 2026-12-24T18:20:25Z
        p.timeZone = TimeZone(secondsFromGMT: -5 * 3600)!
        return p
    }

    private func file(_ name: String, _ text: String = "x") throws -> URL {
        let u = temp.appendingPathComponent(name)
        try Data(text.utf8).write(to: u)
        return u
    }

    private func text(_ u: URL) throws -> String { try String(contentsOf: u, encoding: .utf8) }

    func testTablesMatchDesktop() throws {
        let t = try tables()
        XCTAssertEqual(Rules.assetTasks, strings(t["assetTasks"]))
        XCTAssertEqual(Rules.envTasks, strings(t["envTasks"]))
        let labels = try XCTUnwrap(t["taskLabels"]?.object)
        XCTAssertEqual(Rules.taskLabels, Dictionary(uniqueKeysWithValues: labels.keys.map { ($0, labels.text($0)) }))
        let cats = (t["categories"]?.array ?? []).compactMap(\.array).map {
            Rules.Category(id: $0[0].string!, label: $0[1].string!, meshType: $0[2].string!, tasks: strings($0[3]),
                           hasModel: $0[4] == .bool(true))
        }
        XCTAssertEqual(Rules.categories, cats)
        let statuses = (t["statuses"]?.array ?? []).map(strings).map { Rules.Status(id: $0[0], label: $0[1], color: $0[2]) }
        XCTAssertEqual(Rules.statuses, statuses)
        XCTAssertEqual(Rules.imageExtensions.sorted(), strings(t["images"]))
        let lay = try XCTUnwrap(t["layout"]?.object)
        XCTAssertEqual(Layout.defaults, Dictionary(uniqueKeysWithValues: lay.keys.map { ($0, lay.text($0)) }))
        XCTAssertEqual(Layout(nil).reserved.sorted(), strings(t["reserved"]))
        let rollups = t["rollup"]?.array ?? []
        XCTAssertGreaterThan(rollups.count, 500)
        for r in rollups {
            let pair = r.array!
            XCTAssertEqual(Rules.rollup(strings(pair[0])), pair[1].string, "\(strings(pair[0]))")
        }
    }

    /// The same steps as golden.py; its check compares the files.
    func testMakesTheSameProject() throws {
        let parent = golden.appendingPathComponent("swift")
        try FileIO.makeFolder(parent)
        let root = try Project.create(named: "Golden Test", in: parent)
        var p = try open(root)
        p.userID = try p.addMember(named: "Zoë Ana Lopez")
        XCTAssertEqual(p.userID, "zo_ana_lopez")
        _ = try p.addMember(named: "Bo")
        _ = try p.createAsset(named: "Hero", category: "Character")
        _ = try p.createAsset(named: "Crate", category: "Prop", description: try tables().text("text"))
        _ = try p.createAsset(named: "Brick", category: "Material")
        _ = try p.createAsset(named: "Sun", category: "Lighting")
        _ = try p.createEnvironment(named: "Harbor", description: "Docks")
        _ = try p.createAsset(named: "Lamp", category: "Prop", environment: "Harbor")
        let items = try p.items()
        XCTAssertEqual(items.map(\.key).sorted(), ["Characters/Hero", "Environments/Harbor", "Environments/Harbor/Lamp",
                                                   "Materials/Brick", "Props/Lighting/Sun", "Props/Prop/Crate"])
        try p.setStatus(items.first { $0.name == "Hero" }!, task: "CONCEPT", to: "wip")
        try p.setStatus(items.first { $0.name == "Harbor" }!, task: "CONCEPT", to: "review")
    }

    func testReadsTheDesktopProject() throws {
        let p = try open(golden.appendingPathComponent("python/Golden Test"))
        XCTAssertEqual(p.team.map(\.name), ["Bo", "Zoë Ana Lopez"])
        let items = try p.items()
        XCTAssertEqual(items.count, 6)
        XCTAssertEqual(items.first { $0.name == "Crate" }?.description, try tables().text("text"))
        XCTAssertEqual(items.first { $0.name == "Lamp" }?.environment, "Harbor")
        XCTAssertEqual(items.first { $0.name == "Harbor" }?.status, "review")
    }

    func testConceptArt() throws {
        let parent = golden.appendingPathComponent("art")
        try FileIO.makeFolder(parent)
        let p = try open(try Project.create(named: "Art", in: parent), user: "me")
        let hero = try XCTUnwrap(p.item(at: p.createAsset(named: "Hero", category: "Character"), environment: false))
        let first = try p.addConcept(file("Untitled_Artwork.png", String(repeating: "a", count: 3000)), to: hero)
        XCTAssertEqual(first.lastPathComponent, "Hero_Concept_01.png")
        XCTAssertEqual(first.deletingLastPathComponent().lastPathComponent, "Ref")
        XCTAssertEqual(try p.addConcept(file("b.JPG"), to: hero).lastPathComponent, "Hero_Concept_02.jpg")

        let layered = try p.addConcept(file("one.procreate", "one"), to: hero)
        XCTAssertEqual(layered.lastPathComponent, "Hero_Concept.procreate")
        _ = try p.addConcept(file("two.procreate", "two"), to: hero)
        _ = try p.addConcept(file("three.procreate", "three"), to: hero)
        XCTAssertEqual(try text(layered), "three")
        XCTAssertEqual(try p.addConcept(layered, to: hero), layered)               // the project's own file: left alone
        XCTAssertEqual(try text(layered), "three")
        let kept = hero.folder.appendingPathComponent(".local/Kept_20261224_132025")
        XCTAssertEqual(try text(kept.appendingPathComponent("Hero_Concept.procreate")), "one")
        XCTAssertEqual(try text(kept.appendingPathComponent("Hero_Concept_2.procreate")), "two")
        XCTAssertThrowsError(try p.addConcept(file("notes.txt"), to: hero))

        let now = try XCTUnwrap(p.item(at: hero.folder, environment: false))
        XCTAssertEqual(now.concept?.status, "wip")
        XCTAssertEqual(now.references.map(\.lastPathComponent), ["Hero_Concept_01.png", "Hero_Concept_02.jpg"])
        XCTAssertEqual(now.layered, [layered])
        XCTAssertEqual(now.thumbnail?.lastPathComponent, "Hero_Concept_01.png")
        try p.setStatus(now, task: "CONCEPT", to: "review")
        _ = try p.addConcept(file("c.png"), to: now)                               // Review stays Review
        XCTAssertEqual(p.item(at: hero.folder, environment: false)?.concept?.status, "review")
        try p.setStatus(now, task: "CONCEPT", to: "wip")
    }

    /// What the desktop apps store in a file and the iPad doesn't know is kept, in order.
    func testStatusKeepsEverythingElse() throws {
        let p = try open(try Project.create(named: "Keep", in: temp), user: "me")
        let dir = try p.createAsset(named: "Pell", category: "Character")
        let f = dir.appendingPathComponent("asset.json")
        let before = """
            {
              "schema": 1,
              "zeta": {
                "sha1": "ab",
                "mtime": 1798136425.1234567,
                "size": 12345678901234567890,
                "n": -1.5e-07
              },
              "name": "Pell",
              "tags": [],
              "tasks": {
                "MDL": {
                  "status": "review",
                  "extra": null
                },
                "CONCEPT": {
                  "status": "not_started"
                }
              },
              "updated": "old"
            }

            """
        try Data(before.utf8).write(to: f)
        XCTAssertEqual(try JSON(parsing: Data(before.utf8)).fileText(), before)
        try p.setStatus(try XCTUnwrap(p.item(at: dir, environment: false)), task: "CONCEPT", to: "approved")
        let after = before.replacingOccurrences(
            of: "\"status\": \"not_started\"",
            with: "\"status\": \"approved\",\n      \"updated\": \"2026-12-24T13:20:25-05:00\"")
            .replacingOccurrences(of: "\"old\"", with: "\"2026-12-24T13:20:25-05:00\"")
        XCTAssertEqual(try text(f), after)
    }

    func testOldEnvironmentGetsConcept() throws {
        let p = try open(try Project.create(named: "Old", in: temp), user: "me")
        let dir = try p.createEnvironment(named: "Road")
        try Data(#"{"name": "Road", "tasks": {"BLOCKOUT": {"status": "approved"}}}"#.utf8)
            .write(to: dir.appendingPathComponent("environment.json"))
        let road = try XCTUnwrap(p.item(at: dir, environment: true))
        XCTAssertEqual(road.tasks.map(\.id), ["CONCEPT", "BLOCKOUT"])
        XCTAssertEqual(road.status, "approved")
        try p.setStatus(road, task: "CONCEPT", to: "wip")
        XCTAssertEqual(p.item(at: dir, environment: true)?.status, "wip")
    }

    func testRefusals() throws {
        let p = try open(try Project.create(named: "No", in: temp), user: "me")
        _ = try p.createAsset(named: "Crate", category: "Prop")
        XCTAssertThrowsError(try p.createAsset(named: "crate", category: "Prop"))
        XCTAssertThrowsError(try p.createAsset(named: "1Crate", category: "Prop"))
        XCTAssertThrowsError(try p.createAsset(named: "Ref", category: "Character"))
        XCTAssertThrowsError(try p.createAsset(named: "Lamp", category: "Prop", environment: "Nowhere"))
        XCTAssertThrowsError(try Project.create(named: "no", in: temp))
        XCTAssertThrowsError(try Project.create(named: "../x", in: temp))
        XCTAssertThrowsError(try Project(opening: temp))
        for bad in ["{", "[1,]", "{\"a\":1} x", "\"\\ud800\"", "-", ""] {
            XCTAssertThrowsError(try JSON(parsing: Data(bad.utf8)), bad)
        }
        XCTAssertEqual(try JSON(parsing: Data(#""\ud83c\udfa8 \/ \u00e9""#.utf8)), .string("🎨 / é"))
    }

    func testRenamedFolders() throws {
        let root = try Project.create(named: "Named", in: temp)
        try Data(#"{"names": {"characters": "Heroes", "ref": "../../out", "concept_file": "{asset}_Art"}}"#.utf8)
            .write(to: root.appendingPathComponent(".gmscreen/layout.json"))
        let p = try open(root, user: "me")
        let dir = try p.createAsset(named: "Pell", category: "Character")
        XCTAssertEqual(dir.deletingLastPathComponent().lastPathComponent, "Heroes")
        let saved = try p.addConcept(file("a.png"), to: XCTUnwrap(p.item(at: dir, environment: false)))
        XCTAssertEqual(saved.lastPathComponent, "Pell_Art_01.png")
        XCTAssertEqual(saved.deletingLastPathComponent().lastPathComponent, "Ref")
        XCTAssertEqual(try p.items().map(\.key), ["Heroes/Pell"])
    }
}
