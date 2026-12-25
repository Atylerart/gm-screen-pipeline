import Foundation

/// The pipeline's tasks, categories, statuses and naming: the iPad copy of src/gms_core/model.py.
/// ipad/CoreTests compares every table and generated file here with the Python code, so the two can't drift apart.
enum Rules {
    static let schemaVersion = "1"
    static let assetJSON = "asset.json"
    static let envJSON = "environment.json"
    static let concept = "CONCEPT"

    static let assetTasks = ["CONCEPT", "SCULPT", "MDL", "TEX", "RIG", "ANIM", "IMAGES", "IMPLEMENT"]
    static let envTasks = ["CONCEPT", "BLOCKOUT", "LAYOUT", "DRESSING", "LIGHTING", "POLISH"]
    static let taskLabels = [
        "CONCEPT": "Concept", "SCULPT": "Sculpting", "MDL": "Modeling", "TEX": "Texturing", "RIG": "Rigging",
        "ANIM": "Animation", "IMAGES": "Images", "IMPLEMENT": "Implementation", "BLOCKOUT": "Blockout", "LAYOUT": "Layout",
        "DRESSING": "Set Dressing", "LIGHTING": "Lighting", "POLISH": "Polish",
    ]

    struct Category: Equatable, Identifiable {
        let id, label, meshType: String
        let tasks: [String]
        let hasModel: Bool
    }

    private static let modelTasks = ["CONCEPT", "MDL", "TEX", "IMPLEMENT"]
    static let categories = [
        Category(id: "Character", label: "Character", meshType: "SKELETAL",
                 tasks: ["CONCEPT", "SCULPT", "MDL", "TEX", "RIG", "ANIM", "IMPLEMENT"], hasModel: true),
        Category(id: "Weapon", label: "Weapon", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Vehicle", label: "Vehicle", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Prop", label: "Prop", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Foliage", label: "Foliage", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Rock", label: "Rock", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Architecture", label: "Architecture", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "ModularKit", label: "Modular Kit", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Terrain", label: "Terrain", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Decal", label: "Decal", meshType: "STATIC", tasks: ["CONCEPT", "TEX", "IMPLEMENT"], hasModel: false),
        Category(id: "Material", label: "Material", meshType: "STATIC", tasks: ["CONCEPT", "TEX", "IMPLEMENT"],
                 hasModel: false),
        Category(id: "VFXMesh", label: "VFX Mesh", meshType: "STATIC", tasks: modelTasks, hasModel: true),
        Category(id: "Lighting", label: "Lighting", meshType: "STATIC", tasks: ["CONCEPT", "IMPLEMENT"], hasModel: false),
        Category(id: "UI", label: "2D / UI", meshType: "STATIC", tasks: ["IMAGES"], hasModel: false),
    ]

    static func category(_ id: String) -> Category { categories.first { $0.id == id } ?? categories[3] }

    struct Status: Equatable, Identifiable {
        let id, label, color: String
    }

    static let statuses = [
        Status(id: "not_started", label: "Not Started", color: "#6b7280"),
        Status(id: "ready", label: "Ready", color: "#14b8a6"),
        Status(id: "wip", label: "In Progress", color: "#3b82f6"),
        Status(id: "review", label: "Review", color: "#f59e0b"),
        Status(id: "retake", label: "Retake", color: "#ef4444"),
        Status(id: "approved", label: "Approved", color: "#22c55e"),
        Status(id: "on_hold", label: "On Hold", color: "#a855f7"),
        Status(id: "omitted", label: "Omitted", color: "#52525b"),
    ]

    static func status(_ id: String) -> Status { statuses.first { $0.id == id } ?? statuses[0] }

    /// An item's status from its task statuses. Omitted tasks are ignored.
    static func rollup(_ all: [String]) -> String {
        let active = all.filter { $0 != "omitted" }
        if all.isEmpty { return "not_started" }
        if active.isEmpty { return "omitted" }
        if active.allSatisfy({ $0 == "approved" }) { return "approved" }
        for s in ["retake", "review"] where active.contains(s) { return s }
        if active.contains("wip") || active.contains("approved") { return "wip" }
        if active.allSatisfy({ $0 == "on_hold" }) { return "on_hold" }
        if active.contains("ready") { return "ready" }
        if active.contains("on_hold") { return "on_hold" }
        return "not_started"
    }

    /// nil when the name is fine, else the reason.
    static func nameProblem(_ name: String) -> String? {
        if name.isEmpty { return "The name is empty." }
        if name.range(of: "^[A-Za-z][A-Za-z0-9_]*$", options: .regularExpression) == nil {
            return "Start with a letter, then use only letters, digits and _."
        }
        return nil
    }

    static let imageExtensions: Set<String> = ["png", "jpg", "jpeg", "tga", "tif", "tiff", "bmp", "webp", "exr"]
    /// Layered paintings (src/gms_core/concept.py PAINT_EXTS).
    static let paintingExtensions = ["psd", "psb"]

    // MARK: new asset.json / environment.json

    static func newTask() -> JSON {
        .object(JSONObject([("status", .string("not_started")), ("assignee", .string("")), ("file", .string("")),
                            ("updated", .string(""))]))
    }

    static func newAsset(name: String, category id: String, environment: String, user: String, description: String,
                         time: String) -> JSONObject {
        let c = category(id)
        let prefix = c.meshType == "SKELETAL" ? "SK_" : "SM_"
        return JSONObject([
            ("schema", .number(schemaVersion)), ("type", .string("asset")), ("name", .string(name)),
            ("category", .string(id)), ("kind", .string(environment.isEmpty ? "library" : "unique")),
            ("environment", .string(environment)), ("mesh_type", .string(c.meshType.lowercased())),
            ("engine_name", .string(c.hasModel ? prefix + name : "")), ("texture_size", .number("2048")),
            ("texel_density_target", .number("512")), ("description", .string(description)), ("tags", .array([])),
            ("created", .string(time)), ("created_by", .string(user)), ("updated", .string(time)),
            ("naming", .string("ue")), ("tasks", .object(JSONObject(c.tasks.map { ($0, newTask()) }))),
            ("exports", .object(JSONObject())),
        ])
    }

    static func newEnvironment(name: String, user: String, description: String, time: String) -> JSONObject {
        JSONObject([
            ("schema", .number(schemaVersion)), ("type", .string("environment")), ("name", .string(name)),
            ("description", .string(description)), ("created", .string(time)), ("created_by", .string(user)),
            ("updated", .string(time)), ("naming", .string("ue")),
            ("tasks", .object(JSONObject(envTasks.map { ($0, newTask()) }))),
        ])
    }
}

/// Folder and file names of a project (src/gms_core/layout.py). A project can change them in .gmscreen/layout.json.
struct Layout {
    static let defaults = [
        "characters": "Characters", "props": "Props", "materials": "Materials", "environments": "Environments",
        "ref": "Ref", "export": "Export", "animations": "Animations", "concept_file": "{asset}_Concept",
    ]
    private var names = Layout.defaults

    init(_ data: JSONObject?) {
        guard let saved = data?["names"]?.object else { return }
        for key in Layout.defaults.keys {
            let v = saved.text(key).trimmingCharacters(in: .whitespaces)
            // A name that could leave the project folder is ignored, as on desktop.
            if !v.isEmpty, !v.contains("/"), !v.contains("\\"), !v.hasPrefix(".") { names[key] = v }
        }
        if !self["concept_file"].contains("{asset}") { names["concept_file"] = Layout.defaults["concept_file"] }
    }

    subscript(role: String) -> String { names[role] ?? Layout.defaults[role] ?? "" }

    func conceptFile(_ name: String) -> String { self["concept_file"].replacingOccurrences(of: "{asset}", with: name) }

    /// Names an asset can't have (they are folders inside assets and environments).
    var reserved: Set<String> {
        Set(["ref", "export", "animations"].map { self[$0].lowercased() } + [".local", ".pipeline"])
    }
}
