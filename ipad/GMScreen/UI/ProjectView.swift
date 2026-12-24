import SwiftUI

/// The open project: assets and environments on the left, the picked one on the right.
struct ProjectView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var session: Session
    @Environment(\.scenePhase) private var phase
    @State private var search = ""
    @State private var creating: NewItemView.Kind?

    private struct Group: Identifiable {
        let id: String
        let items: [Item]
    }

    /// Characters, props by category, materials, then each environment with its own assets.
    private var groups: [Group] {
        let found = session.items.filter {
            search.isEmpty || $0.name.localizedCaseInsensitiveContains(search)
                || $0.description.localizedCaseInsensitiveContains(search)
        }
        let shared = Rules.categories.map { c in
            Group(id: c.label, items: found.filter { !$0.isEnvironment && $0.environment.isEmpty && $0.category == c.id })
        }
        let envs = session.environments.map { e in
            Group(id: "Environment: \(e.name)",
                  items: found.filter { $0.key == e.key || (!$0.isEnvironment && $0.key.hasPrefix(e.key + "/")) })
        }
        return (shared + envs).filter { !$0.items.isEmpty }
    }

    var body: some View {
        NavigationSplitView {
            List(selection: $session.selection) {
                ForEach(groups) { g in
                    Section(g.id) { ForEach(g.items) { ItemRow(item: $0).tag($0.key) } }
                }
            }
            .overlay {
                if session.items.isEmpty {
                    if session.loaded {
                        ContentUnavailableView("No Assets Yet", systemImage: "square.dashed",
                                               description: Text("Tap + to make the first asset or environment."))
                    } else { ProgressView("Reading the project…") }
                }
            }
            .searchable(text: $search, prompt: "Name or description")
            .refreshable { await session.reload() }
            .navigationTitle(session.project.name)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { model.close() } label: { Label("Projects", systemImage: "chevron.backward") }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker("Paint in", selection: $model.paintingApp) {
                            ForEach(PaintingApp.allCases) { Text($0.label).tag($0) }
                        }
                    } label: { Label("Painting App", systemImage: "gearshape") }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Button("New Asset") { creating = .asset }
                        Button("New Environment") { creating = .environment }
                    } label: { Label("New", systemImage: "plus") }
                }
            }
        } detail: {
            if let item = session.selected {
                ItemView(session: session, item: item).id(item.key)
            } else {
                ContentUnavailableView("Pick an Asset or Environment", systemImage: "paintbrush.pointed")
            }
        }
        .safeAreaInset(edge: .bottom) {
            if !session.message.isEmpty {
                Text(session.message).padding(.horizontal, 16).padding(.vertical, 10)
                    .background(.thinMaterial, in: Capsule()).padding(.bottom, 8)
            }
        }
        .task { if !session.loaded { await session.reload() } }
        .onChange(of: phase) { _, new in if new == .active { Task { await session.reload() } } }
        .sheet(item: $creating) { NewItemView(session: session, kind: $0) }
        .sheet(isPresented: Binding(get: { session.needsUser }, set: { _ in })) { UserView(session: session) }
        .sheet(isPresented: Binding(get: { !session.needsUser && session.loaded && !model.incoming.isEmpty },
                                    set: { _ in })) { IncomingView(session: session) }
    }
}

struct ItemRow: View {
    let item: Item

    var body: some View {
        HStack(spacing: 12) {
            Thumbnail(url: item.thumbnail, side: 52)
            VStack(alignment: .leading, spacing: 4) {
                Text(item.name).font(.headline)
                if let c = item.concept {
                    HStack(spacing: 4) {
                        Text("Concept").foregroundStyle(.secondary)
                        StatusLabel(status: c.status)
                    }
                    .font(.caption)
                }
            }
        }
    }
}

struct StatusLabel: View {
    let status: String

    var body: some View {
        let s = Rules.status(status)
        HStack(spacing: 5) {
            Circle().fill(Color(hex: s.color)).frame(width: 9, height: 9)
            Text(s.label)
        }
    }
}

extension Color {
    init(hex: String) {
        let v = UInt32(hex.dropFirst(), radix: 16) ?? 0
        self.init(red: Double(v >> 16 & 255) / 255, green: Double(v >> 8 & 255) / 255, blue: Double(v & 255) / 255)
    }
}

/// Who is using this iPad: changes are recorded under this team member, as on desktop.
private struct UserView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var session: Session
    @State private var name = ""

    var body: some View {
        NavigationStack {
            Form {
                if !session.project.team.isEmpty {
                    Section("Who are you?") {
                        ForEach(session.project.team) { m in Button(m.name) { session.setUser(m.id) } }
                    }
                }
                Section("Someone new") {
                    TextField("Your name", text: $name)
                    Button("Add to Team") { Task { await session.addUser(named: name) } }
                        .disabled(name.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .navigationTitle(session.project.name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close Project") { model.close() } } }
        }
        .interactiveDismissDisabled()
    }
}

/// Where drawings brought to the app go: which item, and for a painting, whether it is a new one or a new version.
private struct IncomingView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var session: Session
    @State private var key = ""
    @State private var choices: [URL: Project.Destination] = [:]

    private var item: Item? { session.items.first { $0.key == key } }

    /// The item they were added from, else the one with a painting of that name, else the last one worked on.
    private var startingKey: String {
        if let from = model.incomingItem { return from }
        let owners = session.items.filter { item in
            model.incoming.contains { Project.isPainting($0) && Project.original(of: $0, in: item) != nil }
        }
        return (owners.first { $0.key == session.lastItem?.key } ?? owners.first ?? session.lastItem)?.key ?? ""
    }

    private func destination(_ file: URL, _ item: Item) -> Project.Destination {
        guard Project.isPainting(file) else { return .reference }
        if let c = choices[file] { return c }
        if let old = Project.original(of: file, in: item) { return .replace(old.url) }
        return .newPainting
    }

    private func save(_ item: Item) {
        let files = model.incoming.map { (file: $0, destination: destination($0, item)) }
        model.incoming = []
        model.incomingItem = nil
        session.selection = item.key
        Task { await session.save(files, to: item) }
    }

    var body: some View {
        NavigationStack {
            Form {
                Picker("Save to", selection: $key) {
                    if item == nil { Text("Pick one").tag("") }
                    ForEach(session.items) { Text($0.name).tag($0.key) }
                }
                .pickerStyle(.navigationLink)
                if let item {
                    ForEach(model.incoming, id: \.self) { file in
                        Section(file.lastPathComponent) {
                            if Project.isPainting(file) {
                                Picker("Save as", selection: Binding(get: { destination(file, item) },
                                                                     set: { choices[file] = $0 })) {
                                    Text("New painting").tag(Project.Destination.newPainting)
                                    ForEach(item.paintings) { p in
                                        Text("New version of \(p.name)").tag(Project.Destination.replace(p.url))
                                    }
                                }
                            } else {
                                Text("Goes in the Ref folder").foregroundStyle(.secondary)
                            }
                        }
                    }
                }
            }
            .navigationTitle("Save Concept Art")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { model.clearIncoming() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { if let item { save(item) } }.disabled(item == nil)
                }
            }
        }
        .interactiveDismissDisabled()
        .onAppear { key = startingKey }
        .onChange(of: key) { choices = [:] }
    }
}

struct NewItemView: View {
    enum Kind: String, Identifiable { case asset, environment; var id: String { rawValue } }

    @ObservedObject var session: Session
    let kind: Kind
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var details = ""
    @State private var category = "Character"
    @State private var environment = ""
    @State private var problem = ""
    @State private var saving = false

    private func create() {
        saving = true
        Task {
            defer { saving = false }
            do {
                if kind == .asset {
                    try await session.createAsset(named: name, category: category,
                                                  environment: session.environments.first { $0.key == environment },
                                                  description: details.trimmingCharacters(in: .whitespacesAndNewlines))
                } else {
                    try await session.createEnvironment(
                        named: name, description: details.trimmingCharacters(in: .whitespacesAndNewlines))
                }
                dismiss()
            } catch { problem = error.localizedDescription }
        }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Name, e.g. WoodenCrate", text: $name).autocorrectionDisabled()
                        .textInputAutocapitalization(.words)
                    if kind == .asset {
                        Picker("Category", selection: $category) {
                            ForEach(Rules.categories) { Text($0.label).tag($0.id) }
                        }
                        Picker("Belongs to", selection: $environment) {
                            Text("Whole project").tag("")
                            ForEach(session.environments) { Text($0.name).tag($0.key) }
                        }
                    }
                    TextField("Description", text: $details, axis: .vertical).lineLimit(3...)
                } footer: {
                    if !problem.isEmpty {
                        Text(problem).foregroundStyle(.red)
                    } else if !name.isEmpty, let p = Rules.nameProblem(name) {
                        Text(p).foregroundStyle(.red)
                    }
                }
            }
            .navigationTitle(kind == .asset ? "New Asset" : "New Environment")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Create", action: create).disabled(saving || Rules.nameProblem(name) != nil)
                }
            }
        }
    }
}
