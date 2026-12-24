import Foundation
import SwiftUI

/// A project opened before. The bookmark is the permission to open its folder again without the Files picker.
struct RecentProject: Codable, Identifiable, Equatable {
    var id = UUID()
    var name: String
    var place: String
    var bookmark: Data
    var userID = ""
    var lastItem = ""               // the item whose concept art was worked on last
}

/// The apps paintings open in. Both import a copy, so the work comes back by sharing it to GM's Screen.
enum PaintingApp: String, CaseIterable, Identifiable {
    case procreate, photoshop
    var id: String { rawValue }
    var label: String { self == .procreate ? "Procreate" : "Photoshop" }
}

/// Runs file work one piece at a time, off the main thread, so two changes to one file can't cross.
actor FileWorker {
    func run<T>(_ work: () throws -> T) rethrows -> T { try work() }
}

@MainActor
final class AppModel: ObservableObject {
    @Published private(set) var recents: [RecentProject] = []
    @Published private(set) var session: Session?
    @Published private(set) var opening = false
    @Published var incoming: [URL] = []             // staged drawings, waiting for the person to say where they go
    var incomingItem: String?                       // the item they were added from, if any
    @Published var paintingApp = PaintingApp(rawValue: UserDefaults.standard.string(forKey: "paintingApp") ?? "")
        ?? .procreate {
        didSet { UserDefaults.standard.set(paintingApp.rawValue, forKey: "paintingApp") }
    }
    @Published var hasProblem = false
    private(set) var problem = ""
    private let worker = FileWorker()

    private static let recentsKey = "recentProjects"

    init() {
        if let d = UserDefaults.standard.data(forKey: AppModel.recentsKey),
           let r = try? JSONDecoder().decode([RecentProject].self, from: d) { recents = r }
        #if DEBUG
        startSelfTest()
        #endif
    }

    func report(_ error: Error) {
        problem = error.localizedDescription
        hasProblem = true
    }

    private func saveRecents() {
        UserDefaults.standard.set(try? JSONEncoder().encode(recents), forKey: AppModel.recentsKey)
    }

    func update(_ recent: RecentProject) {
        recents.removeAll { $0.id == recent.id }
        recents.insert(recent, at: 0)
        saveRecents()
    }

    /// Take a project off the list. Its files are not touched.
    func forget(_ recent: RecentProject) {
        recents.removeAll { $0.id == recent.id }
        saveRecents()
    }

    // MARK: opening

    func open(_ recent: RecentProject) {
        Task {
            opening = true
            defer { opening = false }
            do {
                var stale = false
                let url = try URL(resolvingBookmarkData: recent.bookmark, bookmarkDataIsStale: &stale)
                try await start(url, recent: recent, renew: stale)
            } catch let e as ProjectError {
                report(e)
            } catch {
                report(ProjectError("\(recent.name) can't be reached in \(recent.place). If it is on a network folder, "
                                    + "connect to it in Files first; otherwise open its folder again."))
            }
        }
    }

    /// Open a folder picked in Files.
    func open(folder: URL) {
        Task {
            opening = true
            defer { opening = false }
            do { try await start(folder, recent: nil, renew: true) } catch { report(error) }
        }
    }

    /// Make a project folder inside a folder picked in Files, and open it.
    func create(named name: String, in parent: URL) {
        Task {
            opening = true
            defer { opening = false }
            let access = parent.startAccessingSecurityScopedResource()
            defer { if access { parent.stopAccessingSecurityScopedResource() } }
            do {
                let root = try await worker.run { try Project.create(named: name, in: parent) }
                try await start(root, recent: nil, renew: true)
            } catch { report(error) }
        }
    }

    private func start(_ url: URL, recent: RecentProject?, renew: Bool) async throws {
        let access = url.startAccessingSecurityScopedResource()
        do {
            let project = try await worker.run { try Project(opening: url) }
            let known = recent ?? recents.first { $0.name == project.name && $0.place == AppModel.place(of: url) }
            var r = known ?? RecentProject(name: project.name, place: "", bookmark: Data())
            if renew || r.bookmark.isEmpty { r.bookmark = try url.bookmarkData() }
            r.name = project.name
            r.place = AppModel.place(of: url)
            update(r)
            session = Session(project: project, recent: r, access: access ? url : nil, app: self)
        } catch {
            if access { url.stopAccessingSecurityScopedResource() }
            throw error
        }
    }

    func close() {
        session?.end()
        session = nil
    }

    /// Where a folder is, in the words Files uses.
    static func place(of url: URL) -> String {
        let p = url.path
        if p.contains("/Mobile Documents/") { return "iCloud Drive" }
        if p.contains("/LiveFiles/") { return "Network folder or drive" }
        if p.contains("/File Provider Storage") || p.contains("/Containers/Data/Application/") { return "On My iPad" }
        return "Files"
    }

    // MARK: drawings shared to the app

    func receive(_ url: URL) {
        guard url.isFileURL else { return }
        do {
            if let problem = Project.problem(with: url) { throw ProjectError(problem) }
            if incoming.isEmpty { incomingItem = nil }
            incoming.append(try AppModel.stage(url))
        } catch { report(error) }
        if url.path.contains("/Documents/Inbox/") { try? FileManager.default.removeItem(at: url) }
    }

    /// Ask where staged files go, starting from an item.
    func ask(_ staged: [URL], for item: Item) {
        incomingItem = item.key
        incoming += staged
    }

    func clearIncoming() {
        incoming.forEach(AppModel.discard)
        incoming = []
        incomingItem = nil
    }

    /// Copy a file out of another app's reach right away; the permission to read it doesn't last.
    nonisolated static func stage(_ url: URL) throws -> URL {
        let access = url.startAccessingSecurityScopedResource()
        defer { if access { url.stopAccessingSecurityScopedResource() } }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileIO.makeFolder(folder)
        let copy = folder.appendingPathComponent(url.lastPathComponent)
        try FileIO.copy(url, to: copy)
        return copy
    }

    nonisolated static func discard(_ staged: URL) {
        try? FileManager.default.removeItem(at: staged.deletingLastPathComponent())
    }

    #if DEBUG
    /// CI starts the app in a simulator with a project folder (see .github/workflows/ipad.yml).
    private func startSelfTest() {
        let env = ProcessInfo.processInfo.environment
        guard let path = env["GMS_OPEN"] else { return }
        Task {
            do {
                try await start(URL(fileURLWithPath: path), recent: nil, renew: false)
                if let user = env["GMS_USER"] { session?.setUser(user) }
                await session?.reload()
                session?.selection = env["GMS_ITEM"]
                if let file = env["GMS_ADD"], let item = session?.selected {
                    let staged = try AppModel.stage(URL(fileURLWithPath: file))
                    await session?.save([(staged, Project.isPainting(staged) ? .newPainting : .reference)], to: item)
                    if let new = session?.selected { await session?.publish(new.paintings, of: new) }
                }
                if let file = env["GMS_SHARE"] { receive(URL(fileURLWithPath: file)) }
            } catch { report(error) }
        }
    }
    #endif
}

/// One open project.
@MainActor
final class Session: ObservableObject {
    let id = UUID()
    @Published private(set) var project: Project
    @Published private(set) var items: [Item] = []
    @Published private(set) var loading = false
    @Published private(set) var loaded = false
    @Published private(set) var message = ""
    @Published var selection: String?
    private var recent: RecentProject
    private var access: URL?
    private unowned let app: AppModel
    private let worker = FileWorker()

    init(project: Project, recent: RecentProject, access: URL?, app: AppModel) {
        self.project = project
        self.recent = recent
        self.access = access
        self.app = app
        if project.team.contains(where: { $0.id == recent.userID }) { self.project.userID = recent.userID }
    }

    func end() {
        access?.stopAccessingSecurityScopedResource()
        access = nil
    }

    var selected: Item? { items.first { $0.key == selection } }
    var environments: [Item] { items.filter(\.isEnvironment) }
    var lastItem: Item? { items.first { $0.key == recent.lastItem } }
    var needsUser: Bool { project.userID.isEmpty }

    func setUser(_ id: String) {
        project.userID = id
        recent.userID = id
        app.update(recent)
    }

    func addUser(named name: String) async {
        let p = project
        await attempt {
            let id = try await self.worker.run { try p.addMember(named: name) }
            self.setUser(id)
        }
    }

    func reload() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }
        let p = project
        await attempt {
            self.items = try await self.worker.run { try p.items() }
            self.loaded = true
        }
    }

    private func attempt(_ work: () async throws -> Void) async {
        do { try await work() } catch { app.report(error) }
    }

    /// Read one item again after changing it.
    private func refresh(_ item: Item) async {
        let p = project
        let new = await worker.run { p.item(at: item.folder, environment: item.isEnvironment) }
        if let new, let i = items.firstIndex(where: { $0.key == item.key }) { items[i] = new }
    }

    func setStatus(_ item: Item, task: String, to status: String) async {
        let p = project
        await attempt { try await self.worker.run { try p.setStatus(item, task: task, to: status) } }
        await refresh(item)
    }

    /// Remember the item, so the painting that comes back is offered to it first.
    func startPainting(_ item: Item) async {
        recent.lastItem = item.key
        app.update(recent)
        let p = project
        await attempt { try await self.worker.run { try p.markStarted(item) } }
        await refresh(item)
    }

    /// Make a blank painting and return its file.
    func newPainting(for item: Item) async -> URL? {
        let p = project
        var made: URL?
        await attempt { made = try await self.worker.run { try p.newPainting(for: item) } }
        await startPainting(item)
        return made
    }

    /// Save staged files (AppModel.stage) to an item.
    func save(_ files: [(file: URL, destination: Project.Destination)], to item: Item) async {
        var saved: [String] = []
        for f in files {
            // Read again each time: the names the last file took are taken now.
            let p = project
            await attempt {
                saved.append(try await self.worker.run {
                    let now = p.item(at: item.folder, environment: item.isEnvironment) ?? item
                    return try p.save(f.file, to: now, as: f.destination).lastPathComponent
                })
            }
            AppModel.discard(f.file)
        }
        await refresh(item)
        if !saved.isEmpty { show("Saved \(saved.joined(separator: ", ")) to \(item.name)") }
    }

    func publish(_ paintings: [Painting], of item: Item) async {
        let p = project
        await attempt {
            let done = try await self.worker.run { try p.publish(paintings, of: item, flatten: Flatten.png) }
            self.show("Published \(done.map(\.lastPathComponent).joined(separator: ", ")) to Ref")
        }
        await refresh(item)
    }

    func createAsset(named name: String, category: String, environment: Item?, description: String) async throws {
        let p = project
        let folder = try await worker.run {
            try p.createAsset(named: name, category: category, environment: environment?.folder.lastPathComponent ?? "",
                              description: description)
        }
        await reload()
        selection = items.first { $0.folder.standardizedFileURL == folder.standardizedFileURL }?.key
    }

    func createEnvironment(named name: String, description: String) async throws {
        let p = project
        let folder = try await worker.run { try p.createEnvironment(named: name, description: description) }
        await reload()
        selection = items.first { $0.folder.standardizedFileURL == folder.standardizedFileURL }?.key
    }

    private func show(_ text: String) {
        message = text
        Task {
            try? await Task.sleep(for: .seconds(4))
            if message == text { message = "" }
        }
    }
}
