import Foundation

struct ProjectError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}

struct TaskState: Hashable, Identifiable {
    let id: String
    let status: String
    let assignee: String
    var label: String { Rules.taskLabels[id] ?? id }
}

struct TeamMember: Hashable, Identifiable {
    let id, name: String
}

/// An asset or environment as shown on screen (read from its folder; never edited in place).
struct Item: Identifiable, Hashable {
    let key: String                 // folder path in the project, e.g. Characters/Pell
    let folder: URL
    let name: String
    let isEnvironment: Bool
    let category: String
    let environment: String
    let description: String
    let tasks: [TaskState]
    let status: String
    let references: [URL]           // images in Ref/
    let layered: [URL]              // <Name>_Concept.procreate / .psd
    let thumbnail: URL?
    var id: String { key }
    var concept: TaskState? { tasks.first { $0.id == Rules.concept } }
}

/// A GM's Screen project folder: the same files, names and rules as the desktop app. Every call reads or writes files
/// and can be slow on a cloud or network folder, so call it off the main thread.
struct Project {
    let root: URL
    let name: String
    let layout: Layout
    let team: [TeamMember]
    var userID = ""
    var clock: () -> Date = Date.init
    var timeZone = TimeZone.current

    static let dataFolder = ".gmscreen"
    private var data: URL { root.appendingPathComponent(Project.dataFolder) }

    // MARK: opening and creating

    init(opening root: URL) throws {
        self.root = root
        let data = root.appendingPathComponent(Project.dataFolder)
        let config = data.appendingPathComponent("project.json")
        guard FileIO.exists(config) else {
            throw ProjectError("\(root.lastPathComponent) is not a GM's Screen project (it has no .gmscreen folder). "
                               + "Pick the project's own folder.")
        }
        guard let cfg = try JSON(parsing: FileIO.read(config)).object else {
            throw ProjectError("The project's settings file (.gmscreen/project.json) can't be read.")
        }
        let given = cfg.text("name")
        name = given.isEmpty ? root.lastPathComponent : given
        layout = Layout(Project.optionalObject(data.appendingPathComponent("layout.json")))
        team = Project.members(Project.optionalObject(data.appendingPathComponent("users.json")))
    }

    /// Make a new project folder inside `parent` and return it.
    static func create(named name: String, in parent: URL) throws -> URL {
        let clean = name.trimmingCharacters(in: .whitespaces)
        if let problem = projectNameProblem(clean) { throw ProjectError(problem) }
        if FileIO.list(parent).contains(where: { $0.name.lowercased() == clean.lowercased() }) {
            throw ProjectError("There is already a folder named \(clean) there.")
        }
        let root = parent.appendingPathComponent(clean)
        let letters = clean.uppercased().filter { ("A"..."Z").contains($0) }
        let cfg = JSONObject([("schema", .number("2")), ("name", .string(clean)),
                              ("issue_prefix", .string(letters.isEmpty ? "GMS" : String(letters.prefix(3))))])
        try FileIO.makeFolder(root.appendingPathComponent(dataFolder))
        try FileIO.write(Data(JSON.object(cfg).fileText().utf8),
                         to: root.appendingPathComponent(dataFolder).appendingPathComponent("project.json"))
        // Blender 5 treats a folder with this file as a project; the desktop add-on relies on it.
        let marker = root.appendingPathComponent(".blender_project")
        try FileIO.makeFolder(marker)
        try FileIO.write(Data("schema_version = 1\nname = \"\(clean)\"\n".utf8),
                         to: marker.appendingPathComponent("project.toml"))
        for role in ["characters", "props", "materials", "environments"] {
            try FileIO.makeFolder(root.appendingPathComponent(Layout.defaults[role]!))
        }
        return root
    }

    static func projectNameProblem(_ name: String) -> String? {
        if name.isEmpty { return "The name is empty." }
        if name.range(of: "^[A-Za-z0-9][A-Za-z0-9 _-]*$", options: .regularExpression) == nil {
            return "Start with a letter or digit, then use only letters, digits, spaces, - and _."
        }
        return nil
    }

    private static func optionalObject(_ url: URL) -> JSONObject? {
        guard FileIO.exists(url), let d = try? FileIO.read(url) else { return nil }
        return try? JSON(parsing: d).object
    }

    private static func members(_ data: JSONObject?) -> [TeamMember] {
        (data?["users"]?.array ?? []).compactMap { $0.object }.filter { !$0.text("id").isEmpty }
            .map { TeamMember(id: $0.text("id"), name: $0.text("name").isEmpty ? $0.text("id") : $0.text("name")) }
    }

    // MARK: team

    /// Add a person to users.json and return their id.
    func addMember(named name: String) throws -> String {
        let clean = name.trimmingCharacters(in: .whitespaces)
        if clean.isEmpty { throw ProjectError("The name is empty.") }
        let file = data.appendingPathComponent("users.json")
        var users: [JSON] = []
        if FileIO.exists(file) { users = try JSON(parsing: FileIO.read(file)).object?["users"]?.array ?? [] }
        let taken = Set(users.compactMap { $0.object?.text("id") })
        let allowed = Set("abcdefghijklmnopqrstuvwxyz0123456789_")
        var base = String(clean.lowercased().replacingOccurrences(of: " ", with: "_").filter { allowed.contains($0) })
        if base.isEmpty { base = "user" }
        var id = base
        var n = 2
        while taken.contains(id) { id = "\(base)\(n)"; n += 1 }
        let initials = clean.split(separator: " ").prefix(2).compactMap { $0.first }.map(String.init).joined().uppercased()
        let colors = ["#3b82f6", "#22c55e", "#f59e0b", "#ef4444", "#a855f7", "#14b8a6", "#ec4899", "#84cc16"]
        users.append(.object(JSONObject([
            ("id", .string(id)), ("name", .string(clean)), ("initials", .string(initials)), ("role", .string("")),
            ("color", .string(colors[users.count % colors.count])), ("active", .bool(true)),
        ])))
        users.sort { ($0.object?.text("id") ?? "") < ($1.object?.text("id") ?? "") }
        try FileIO.write(Data(JSON.object(JSONObject([("users", .array(users))])).fileText().utf8), to: file)
        return id
    }

    // MARK: reading

    /// Every asset and environment. Throws only when the project folder itself can't be reached.
    func items() throws -> [Item] {
        let top = try FileIO.listing(root)
        func folders(_ url: URL) -> [FileIO.Entry] { FileIO.list(url).filter { $0.isFolder && !$0.name.hasPrefix(".") } }
        func under(_ role: String) -> [FileIO.Entry] {
            guard let f = Project.find(layout[role], in: top), f.isFolder else { return [] }
            return folders(f.url)
        }
        var out: [Item] = []
        for a in under("characters") + under("props").flatMap({ folders($0.url) }) + under("materials") {
            if let i = item(at: a.url, environment: false) { out.append(i) }
        }
        for e in under("environments") {
            guard let i = item(at: e.url, environment: true) else { continue }
            out.append(i)
            for a in folders(e.url) where !layout.reserved.contains(a.name.lowercased()) {
                if let i = item(at: a.url, environment: false) { out.append(i) }
            }
        }
        return out
    }

    private static func find(_ name: String, in entries: [FileIO.Entry]) -> FileIO.Entry? {
        entries.first { $0.name == name } ?? entries.first { $0.name.lowercased() == name.lowercased() }
    }

    /// A folder inside an item under its real spelling, or where it would be made.
    private func subfolder(_ name: String, of folder: URL) -> URL {
        Project.find(name, in: FileIO.list(folder))?.url ?? folder.appendingPathComponent(name)
    }

    private func key(of folder: URL) -> String {
        let base = root.standardizedFileURL.pathComponents
        return folder.standardizedFileURL.pathComponents.dropFirst(base.count).joined(separator: "/")
    }

    func item(at folder: URL, environment: Bool) -> Item? {
        let entries = FileIO.list(folder)
        guard let file = Project.find(environment ? Rules.envJSON : Rules.assetJSON, in: entries),
              let raw = try? FileIO.read(file.url), let d = try? JSON(parsing: raw).object else { return nil }
        let name = d.text("name").isEmpty ? folder.lastPathComponent : d.text("name")
        let saved = d["tasks"]?.object ?? JSONObject()
        // Environments made before they had Concept show it as not started; it counts once it is set.
        let known = environment ? Rules.envTasks : Rules.assetTasks
        let tasks: [TaskState] = known.compactMap { id in
            guard let t = saved[id]?.object else {
                return environment && id == Rules.concept ? TaskState(id: id, status: "not_started", assignee: "") : nil
            }
            return TaskState(id: id, status: t.text("status").isEmpty ? "not_started" : t.text("status"),
                             assignee: t.text("assignee"))
        }
        var refs: [FileIO.Entry] = []
        if let r = Project.find(layout["ref"], in: entries), r.isFolder {
            refs = FileIO.list(r.url).filter {
                !$0.isFolder && Rules.imageExtensions.contains($0.url.pathExtension.lowercased())
            }
        }
        let base = layout.conceptFile(name)
        let layered = Rules.layeredExtensions.compactMap { Project.find("\(base).\($0)", in: entries)?.url }
        return Item(key: key(of: folder), folder: folder, name: name, isEnvironment: environment,
                    category: environment ? "Environment" : d.text("category"),
                    environment: environment ? name : d.text("environment"), description: d.text("description"),
                    tasks: tasks, status: Rules.rollup(tasks.filter { saved[$0.id] != nil }.map(\.status)),
                    references: refs.map(\.url), layered: layered,
                    thumbnail: thumbnail(entries, tasks: tasks, references: refs))
    }

    /// thumbnail.png, else the latest task's picture, else the first reference image (as on desktop, which also uses
    /// previews from inside .blend files).
    private func thumbnail(_ entries: [FileIO.Entry], tasks: [TaskState], references: [FileIO.Entry]) -> URL? {
        if let t = Project.find("thumbnail.png", in: entries) { return t.url }
        if let p = Project.find(".pipeline", in: entries) {
            let pics = FileIO.list(p.url.appendingPathComponent("thumbs"))
            for t in tasks.reversed() {
                // A tiny file is a picture of nothing (one flat colour).
                if let f = Project.find("\(t.id).png", in: pics), f.size >= 2048 { return f.url }
            }
        }
        return references.first { $0.url.pathExtension.lowercased() != "exr" }?.url
    }

    // MARK: changing

    private func now() -> String { Project.timestamp(clock(), timeZone) }

    /// 2026-12-24T13:20:25-05:00, as the desktop apps write it.
    static func timestamp(_ date: Date, _ zone: TimeZone) -> String {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = zone
        let c = cal.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        let minutes = abs(zone.secondsFromGMT(for: date)) / 60
        return String(format: "%04d-%02d-%02dT%02d:%02d:%02d", c.year!, c.month!, c.day!, c.hour!, c.minute!, c.second!)
            + (zone.secondsFromGMT(for: date) < 0 ? "-" : "+") + String(format: "%02d:%02d", minutes / 60, minutes % 60)
    }

    /// Add a line to this person's activity file. Informative only: a failure never stops the work.
    private func log(_ action: String, _ key: String, _ more: [(String, String)] = []) {
        var o = JSONObject([("time", .string(now())), ("user", .string(userID)), ("action", .string(action)),
                            ("entity", .string(key))])
        for (k, v) in more where !v.isEmpty { o[k] = .string(v) }
        let folder = data.appendingPathComponent("activity")
        try? FileIO.makeFolder(folder)
        try? FileIO.append(JSON.object(o).lineText() + "\n", to: folder.appendingPathComponent("\(userID).jsonl"))
    }

    /// Set a task's status. The file is read again first, so changes made elsewhere since are kept.
    func setStatus(_ item: Item, task: String, to status: String) throws {
        let file = item.folder.appendingPathComponent(item.isEnvironment ? Rules.envJSON : Rules.assetJSON)
        guard var d = try JSON(parsing: FileIO.read(file)).object else {
            throw ProjectError("\(file.lastPathComponent) of \(item.name) can't be read.")
        }
        var tasks = d["tasks"]?.object ?? JSONObject()
        var t = tasks[task]?.object ?? Rules.newTask().object!
        let old = t.text("status").isEmpty ? "not_started" : t.text("status")
        t["status"] = .string(status)
        t["updated"] = .string(now())
        tasks[task] = .object(t)
        d["tasks"] = .object(tasks)
        d["updated"] = .string(now())
        try FileIO.write(Data(JSON.object(d).fileText().utf8), to: file)
        if old != status { log("status", item.key, [("task", task), ("from", old), ("to", status)]) }
    }

    /// Not Started and Ready become In Progress when work begins, as on desktop.
    func markStarted(_ item: Item) throws {
        if ["not_started", "ready"].contains(item.concept?.status ?? "") {
            try setStatus(item, task: Rules.concept, to: "wip")
        }
    }

    /// Create an asset (in an environment's folder when `environment` is set) and return its folder.
    func createAsset(named name: String, category id: String, environment: String = "",
                     description: String = "") throws -> URL {
        try checkName(name)
        let parent: URL
        if !environment.isEmpty {
            parent = root.appendingPathComponent(layout["environments"]).appendingPathComponent(environment)
            guard FileIO.exists(parent.appendingPathComponent(Rules.envJSON)) else {
                throw ProjectError("The environment \(environment) does not exist.")
            }
        } else if id == "Character" {
            parent = root.appendingPathComponent(layout["characters"])
        } else if id == "Material" || id == "Decal" {
            parent = root.appendingPathComponent(layout["materials"])
        } else {
            parent = root.appendingPathComponent(layout["props"]).appendingPathComponent(id)
        }
        var folders = [layout["ref"], layout["export"]]
        if Rules.category(id).tasks.contains("ANIM") { folders.append(layout["animations"]) }
        if id == "Material" { folders.append("Designer") }
        return try create(name, in: parent, folders: folders, file: Rules.assetJSON,
                          Rules.newAsset(name: name, category: id, environment: environment, user: userID,
                                         description: description, time: now()))
    }

    func createEnvironment(named name: String, description: String = "") throws -> URL {
        try checkName(name)
        return try create(name, in: root.appendingPathComponent(layout["environments"]),
                          folders: [layout["ref"], layout["export"]], file: Rules.envJSON,
                          Rules.newEnvironment(name: name, user: userID, description: description, time: now()))
    }

    private func checkName(_ name: String) throws {
        if let problem = Rules.nameProblem(name) { throw ProjectError(problem) }
        if layout.reserved.contains(name.lowercased()) {
            throw ProjectError("\(name) is the name of a pipeline folder: pick another name.")
        }
    }

    private func create(_ name: String, in parent: URL, folders: [String], file: String, _ d: JSONObject) throws -> URL {
        // Windows doesn't tell Crate from crate, so neither may exist.
        if FileIO.list(parent).contains(where: { $0.name.lowercased() == name.lowercased() }) {
            throw ProjectError("\(name) already exists.")
        }
        let folder = parent.appendingPathComponent(name)
        for f in folders { try FileIO.makeFolder(folder.appendingPathComponent(f)) }
        try FileIO.write(Data(JSON.object(d).fileText().utf8), to: folder.appendingPathComponent(file))
        log("create", key(of: folder))
        return folder
    }

    // MARK: concept art

    /// Save a drawing to an item. A finished image is added to Ref/ as <Name>_Concept_01, _02...; layered art becomes
    /// <Name>_Concept.procreate / .psd beside the .blend. Nothing is overwritten: the layered file it replaces moves
    /// to .local/Kept_<time>/. Returns the saved file.
    func addConcept(_ source: URL, to item: Item) throws -> URL {
        let ext = source.pathExtension.lowercased()
        let base = layout.conceptFile(item.name)
        let target: URL
        if Rules.layeredExtensions.contains(ext) {
            target = item.folder.appendingPathComponent("\(base).\(ext)")
            if source.standardizedFileURL == target.standardizedFileURL { return target }
            let incoming = item.folder.appendingPathComponent("\(base).incoming.\(ext)")
            try? FileManager.default.removeItem(at: incoming)
            try FileIO.copy(source, to: incoming)            // all of it is here before the old one moves
            if FileIO.exists(target) {
                let stamp = String(now().filter(\.isNumber).prefix(14))
                let kept = item.folder.appendingPathComponent(".local")
                    .appendingPathComponent("Kept_\(stamp.prefix(8))_\(stamp.suffix(6))")
                try FileIO.makeFolder(kept)
                try FileIO.move(target, to: Project.free(kept, base, ext))
            }
            try FileIO.move(incoming, to: target)
        } else if Rules.imageExtensions.contains(ext) {
            let ref = subfolder(layout["ref"], of: item.folder)
            try FileIO.makeFolder(ref)
            let number = String(format: "%02d", Project.nextNumber(base, in: FileIO.list(ref)))
            target = ref.appendingPathComponent("\(base)_\(number).\(ext)")
            try FileIO.copy(source, to: target)
        } else {
            throw ProjectError(ext.isEmpty ? "That file has no type. Export it as PNG, JPEG, TIFF, PSD or Procreate."
                               : "GM's Screen can't use .\(ext) files. Export it as PNG, JPEG, TIFF, PSD or Procreate.")
        }
        log("edit", item.key, [("task", Rules.concept), ("text", "concept art: \(target.lastPathComponent)")])
        try markStarted(self.item(at: item.folder, environment: item.isEnvironment) ?? item)
        return target
    }

    private static func free(_ folder: URL, _ base: String, _ ext: String) -> URL {
        var u = folder.appendingPathComponent("\(base).\(ext)")
        var n = 2
        while FileIO.exists(u) { u = folder.appendingPathComponent("\(base)_\(n).\(ext)"); n += 1 }
        return u
    }

    /// One more than the highest <base>_<number> in the folder, whatever the file type.
    private static func nextNumber(_ base: String, in entries: [FileIO.Entry]) -> Int {
        let prefix = base.lowercased() + "_"
        let used = entries.compactMap { e -> Int? in
            let stem = e.url.deletingPathExtension().lastPathComponent.lowercased()
            return stem.hasPrefix(prefix) ? Int(stem.dropFirst(prefix.count)) : nil
        }
        return (used.max() ?? 0) + 1
    }
}
