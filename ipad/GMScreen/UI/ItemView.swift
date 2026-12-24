import QuickLook
import SwiftUI
import UniformTypeIdentifiers

/// One asset or environment: its concept art and its tasks.
struct ItemView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var session: Session
    let item: Item
    @State private var adding = false
    @State private var dropping = false
    @State private var preview: URL?
    @State private var sending: Sending?

    private struct Sending: Identifiable {
        let file: URL
        let app: PaintingApp
        var id: URL { file }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                header
                concept
                tasks
            }
            .padding(24)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .navigationTitle(item.name)
        .navigationBarTitleDisplayMode(.inline)
        .onDrop(of: [.data], isTargeted: $dropping) { drop($0) }
        .overlay {
            if dropping { RoundedRectangle(cornerRadius: 12).stroke(.tint, lineWidth: 4).allowsHitTesting(false) }
        }
        .quickLookPreview($preview, in: item.references)
        .sheet(item: $sending) { SendView(file: $0.file, app: $0.app) }
    }

    private var header: some View {
        HStack(alignment: .top, spacing: 20) {
            Thumbnail(url: item.thumbnail, side: 160)
            VStack(alignment: .leading, spacing: 8) {
                Text(item.name).font(.largeTitle.bold())
                Text(item.isEnvironment ? "Environment" : Rules.category(item.category).label)
                    .foregroundStyle(.secondary)
                StatusLabel(status: item.status)
                if !item.description.isEmpty { Text(item.description) }
            }
        }
    }

    // MARK: concept art

    private var concept: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Concept").font(.title2.bold())
                Spacer()
                if let c = item.concept { statusMenu(c) }
            }
            ForEach(item.paintings) { painting($0) }
            HStack(spacing: 12) {
                Menu {
                    ForEach(PaintingApp.allCases) { app in Button("New Painting in \(app.label)") { create(in: app) } }
                } label: { Label("New Painting", systemImage: "plus") } primaryAction: { create(in: model.paintingApp) }
                .buttonStyle(.bordered)
                Button { adding = true } label: { Label("Add from Files", systemImage: "folder") }
                    .buttonStyle(.bordered)
                    .fileImporter(isPresented: $adding, allowedContentTypes: [.image, .data],
                                  allowsMultipleSelection: true) { result in
                        switch result {
                        case .success(let urls): add(urls)
                        case .failure(let error): model.report(error)
                        }
                    }
            }
            Text("Paintings open as a copy. When you're done, share it from the painting app to GM's Screen as PSD, "
                 + "under the same name.")
                .font(.footnote).foregroundStyle(.secondary)
            Text("Ref").font(.title3.bold())
            if item.references.isEmpty {
                Text("No images yet. Publish puts a painting's finished image here.").foregroundStyle(.secondary)
            } else {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 170), spacing: 14)], spacing: 14) {
                    ForEach(item.references, id: \.self) { url in
                        Button { preview = url } label: {
                            VStack(spacing: 6) {
                                Thumbnail(url: url, side: 170)
                                Text(url.lastPathComponent).font(.caption).lineLimit(1).truncationMode(.middle)
                            }
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
        }
    }

    private func painting(_ p: Painting) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 14) {
                Thumbnail(url: p.url, side: 84)
                paintingName(p).fixedSize()
                Spacer()
                paintingButtons(p)
            }
            HStack(spacing: 14) {
                Thumbnail(url: p.url, side: 84)
                VStack(alignment: .leading, spacing: 8) {
                    paintingName(p)
                    paintingButtons(p)
                }
                Spacer()
            }
        }
    }

    private func paintingName(_ p: Painting) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(p.name).font(.headline)
            HStack(spacing: 5) {
                Circle().fill(p.state.color).frame(width: 9, height: 9)
                Text(p.state.label)
            }
            .font(.subheadline).foregroundStyle(.secondary)
        }
    }

    private func paintingButtons(_ p: Painting) -> some View {
        HStack(spacing: 10) {
            Menu {
                ForEach(PaintingApp.allCases) { app in Button("Open in \(app.label)") { open(p.url, in: app) } }
            } label: {
                Label("Open in \(model.paintingApp.label)", systemImage: "paintbrush.pointed")
            } primaryAction: { open(p.url, in: model.paintingApp) }
            .buttonStyle(.borderedProminent)
            Button("Publish") { Task { await session.publish([p], of: item) } }
                .buttonStyle(.bordered).disabled(p.state == .current)
        }
        .fixedSize()
    }

    private func create(in app: PaintingApp) {
        Task { if let file = await session.newPainting(for: item) { sending = Sending(file: file, app: app) } }
    }

    private func open(_ file: URL, in app: PaintingApp) {
        Task {
            await session.startPainting(item)
            sending = Sending(file: file, app: app)
        }
    }

    private func add(_ urls: [URL]) {
        Task {
            var staged: [URL] = []
            for u in urls {
                do {
                    if let problem = Project.problem(with: u) { throw ProjectError(problem) }
                    staged.append(try await Task.detached { try AppModel.stage(u) }.value)
                } catch { model.report(error) }
            }
            await take(staged)
        }
    }

    /// Images go to Ref. A painting asks whether it is new, unless the item has none yet.
    private func take(_ staged: [URL]) async {
        if !item.paintings.isEmpty, staged.contains(where: Project.isPainting) {
            model.ask(staged, for: item)
        } else {
            await session.save(staged.map { ($0, Project.isPainting($0) ? .newPainting : .reference) }, to: item)
        }
    }

    /// Drawings dragged in from Procreate, Files or Photos in Split View.
    private func drop(_ providers: [NSItemProvider]) -> Bool {
        for p in providers {
            // The first type offered is the closest to the original (the app that is dragged from decides it).
            guard let type = p.registeredTypeIdentifiers.first(where: { UTType($0)?.conforms(to: .data) ?? true })
            else { continue }
            p.loadFileRepresentation(forTypeIdentifier: type) { url, error in
                let staged = Result { () throws -> URL in
                    guard let url else { throw error ?? ProjectError("The dragged file could not be read.") }
                    return try AppModel.stage(url)            // the file is gone when this block returns
                }
                Task { @MainActor in
                    do {
                        let file = try staged.get()
                        if let problem = Project.problem(with: file) {
                            AppModel.discard(file)
                            throw ProjectError(problem)
                        }
                        await take([file])
                    } catch { model.report(error) }
                }
            }
        }
        return !providers.isEmpty
    }

    // MARK: tasks

    private var tasks: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Tasks").font(.title2.bold())
            ForEach(item.tasks) { t in
                HStack {
                    Text(t.label)
                    Spacer()
                    statusMenu(t)
                }
                .padding(.vertical, 4)
                Divider()
            }
        }
    }

    private func statusMenu(_ task: TaskState) -> some View {
        Menu {
            ForEach(Rules.statuses) { s in
                Button {
                    Task { await session.setStatus(item, task: task.id, to: s.id) }
                } label: {
                    if s.id == task.status { Label(s.label, systemImage: "checkmark") } else { Text(s.label) }
                }
            }
        } label: { StatusLabel(status: task.status) }
        .accessibilityLabel("\(task.label) status, \(Rules.status(task.status).label)")
    }
}

/// The system's share sheet for a painting. iPadOS doesn't let an app hand a file to one chosen app, so the title says
/// which one to pick.
private struct SendView: View {
    let file: URL
    let app: PaintingApp
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            Text("Pick \(app.label)").font(.headline).padding()
            ShareSheet(file: file) { dismiss() }
        }
        .presentationDetents([.medium, .large])
    }
}

private struct ShareSheet: UIViewControllerRepresentable {
    let file: URL
    let done: () -> Void

    func makeUIViewController(context: Context) -> UIActivityViewController {
        let c = UIActivityViewController(activityItems: [file], applicationActivities: nil)
        c.completionWithItemsHandler = { _, _, _, _ in done() }
        return c
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

extension Painting.State {
    var label: String {
        switch self {
        case .unpublished: "Not published"
        case .changed: "Changed since it was published"
        case .current: "Published"
        }
    }

    var color: Color { Color(hex: self == .current ? "#22c55e" : self == .changed ? "#f59e0b" : "#6b7280") }
}
