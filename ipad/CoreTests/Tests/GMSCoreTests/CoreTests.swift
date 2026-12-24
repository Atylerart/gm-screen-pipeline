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
        XCTAssertEqual(Rules.paintingExtensions, strings(t["paintings"]))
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

    /// golden.py check then reads this project with GM's Screen.
    func testConceptArt() throws {
        let parent = golden.appendingPathComponent("art")
        try FileIO.makeFolder(parent)
        let p = try open(try Project.create(named: "Art", in: parent), user: "me")
        let folder = try p.createAsset(named: "Hero", category: "Character")
        func hero() throws -> Item { try XCTUnwrap(p.item(at: folder, environment: false)) }
        func names() throws -> [String] { try hero().paintings.map(\.url.lastPathComponent) }

        let first = try p.newPainting(for: hero())
        XCTAssertEqual(try p.newPainting(for: hero()).lastPathComponent, "Hero_Concept_02.psd")
        XCTAssertEqual(try p.save(file("Untitled.PSD"), to: hero(), as: .newPainting).lastPathComponent, "Hero_Concept_03.psd")
        XCTAssertEqual(try names(), ["Hero_Concept.psd", "Hero_Concept_02.psd", "Hero_Concept_03.psd"])
        XCTAssertEqual(try Data(contentsOf: first), try Data(contentsOf: golden.appendingPathComponent("blank.psd")))
        XCTAssertEqual(try hero().concept?.status, "wip")

        // A new version: matched by name, the old one kept.
        let second = try hero().paintings[1].url
        XCTAssertEqual(Project.original(of: try file("hero_concept_02.psd"), in: try hero())?.url, second)
        XCTAssertNil(Project.original(of: try file("other.psd"), in: try hero()))
        _ = try p.save(file("a.psd", "one"), to: hero(), as: .replace(second))
        _ = try p.save(file("a.psd", "two"), to: hero(), as: .replace(second))
        XCTAssertEqual(try p.save(second, to: hero(), as: .replace(second)), second)
        XCTAssertEqual(try text(second), "two")
        let kept = folder.appendingPathComponent(".local/Kept_20261224_132025")
        XCTAssertEqual(try text(kept.appendingPathComponent("Hero_Concept_02_2.psd")), "one")
        XCTAssertTrue(FileIO.exists(kept.appendingPathComponent("Hero_Concept_02.psd")))

        // Images keep their names, apart from ones Publish uses and characters Windows can't store.
        XCTAssertEqual(try p.save(file("Mood board.png"), to: hero(), as: .reference).lastPathComponent, "Mood board.png")
        XCTAssertEqual(try p.save(file("Mood board.png"), to: hero(), as: .reference).lastPathComponent, "Mood board_2.png")
        XCTAssertEqual(try p.save(file("a:b.jpg"), to: hero(), as: .reference).lastPathComponent, "a_b.jpg")
        XCTAssertEqual(try p.save(file("Hero_Concept.png"), to: hero(), as: .reference).lastPathComponent,
                       "Hero_Concept_2.png")
        XCTAssertThrowsError(try p.save(file("x.procreate"), to: hero(), as: .newPainting))
        XCTAssertThrowsError(try p.save(file("notes.txt"), to: hero(), as: .reference))

        // Publish.
        XCTAssertEqual(try hero().paintings.map(\.state), [.unpublished, .unpublished, .unpublished])
        let done = try p.publish([hero().paintings[0]], of: hero()) { _ in Data(repeating: 7, count: 3000) }
        XCTAssertEqual(done.map(\.lastPathComponent), ["Hero_Concept.png"])
        XCTAssertThrowsError(try p.publish([hero().paintings[1]], of: hero()) { $0 })        // not a .psd inside
        XCTAssertEqual(try hero().paintings.map(\.state), [.current, .unpublished, .unpublished])
        try FileManager.default.setAttributes([.modificationDate: Date(timeIntervalSince1970: 1_700_000_000)],
                                              ofItemAtPath: first.path)
        XCTAssertEqual(try hero().paintings[0].state, .current)                              // same content, new date
        let copy = folder.appendingPathComponent("Hero_Concept_04.psd")
        try Concept.blankPSD(width: 8, height: 4).write(to: copy)
        _ = try p.publish([XCTUnwrap(hero().paintings.last)], of: hero()) { _ in Data([1]) }
        try Concept.blankPSD(width: 4, height: 8).write(to: copy)
        XCTAssertEqual(try hero().paintings.last?.state, .changed)
        try p.setStatus(hero(), task: "CONCEPT", to: "review")
        _ = try p.save(file("c.png"), to: hero(), as: .reference)                            // Review stays Review
        XCTAssertEqual(try hero().concept?.status, "review")
    }

    func testFlattenedImageFlag() throws {
        var psd = Concept.blankPSD(width: 2, height: 2)
        XCTAssertTrue(Concept.hasFlattenedImage(psd))
        // image resources: one 0x0421 block (version info), whose fifth byte is "has real merged data"
        for (flag, expected) in [(0, false), (1, true)] as [(UInt8, Bool)] {
            let block: [UInt8] = Array("8BIM".utf8) + [0x04, 0x21, 0, 0, 0, 0, 0, 6, 0, 0, 0, 1, flag, 0]
            psd = Concept.blankPSD(width: 2, height: 2)
            psd.replaceSubrange(30..<34, with: [0, 0, 0, UInt8(block.count)] + block)
            XCTAssertEqual(Concept.hasFlattenedImage(psd), expected)
        }
        XCTAssertFalse(Concept.hasFlattenedImage(Data("8BPS".utf8)))
        XCTAssertFalse(Concept.hasFlattenedImage(Data()))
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
        let saved = try p.save(file("a.png"), to: XCTUnwrap(p.item(at: dir, environment: false)), as: .reference)
        XCTAssertEqual(try p.newPainting(for: XCTUnwrap(p.item(at: dir, environment: false))).lastPathComponent, "Pell_Art.psd")
        XCTAssertEqual(saved.deletingLastPathComponent().lastPathComponent, "Ref")
        XCTAssertEqual(try p.items().map(\.key), ["Heroes/Pell"])
    }
}
