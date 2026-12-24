import QuickLook
import SwiftUI
import UniformTypeIdentifiers

/// One asset or environment: its concept art and its tasks.
struct ItemView: View {
    @EnvironmentObject private var model: AppModel
    @ObservedObject var session: Session
    let item: Item
    @Environment(\.openURL) private var openURL
    @State private var adding = false
    @State private var dropping = false
    @State private var preview: URL?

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
                Text("Concept Art").font(.title2.bold())
                Spacer()
                if let c = item.concept { statusMenu(c) }
            }
            HStack(spacing: 12) {
                if let art = item.layered.first {
                    ShareLink(item: art) {
                        Label("Continue in Procreate", systemImage: "paintbrush.pointed")
                    }
                    .buttonStyle(.borderedProminent)
                    .simultaneousGesture(TapGesture().onEnded { Task { await session.startConcept(item) } })
                } else {
                    Button {
                        Task {
                            await session.startConcept(item)
                            openURL(URL(string: "procreate://")!) { ok in
                                if !ok { model.report(ProjectError("Open Procreate from your Home Screen to start.")) }
                            }
                        }
                    } label: { Label("Start in Procreate", systemImage: "paintbrush.pointed") }
                    .buttonStyle(.borderedProminent)
                }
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
            Text(item.layered.isEmpty
                 ? "When you're done in Procreate, share it to GM's Screen: once as Procreate to keep the layers, and "
                   + "once as PNG for the finished image."
                 : "Procreate opens a copy of \(item.layered[0].lastPathComponent). Share it back to GM's Screen to "
                   + "save your changes to the project.")
                .font(.footnote).foregroundStyle(.secondary)
            if item.references.isEmpty {
                Text("No images in Ref yet.").foregroundStyle(.secondary)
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
                        .contextMenu { ShareLink(item: url) }
                    }
                }
            }
        }
    }

    private func add(_ urls: [URL]) {
        Task {
            var staged: [URL] = []
            for u in urls {
                do {
                    staged.append(try await Task.detached { try AppModel.stage(u) }.value)
                } catch { model.report(error) }
            }
            await session.add(staged, to: item)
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
                    do { await session.add([try staged.get()], to: item) } catch { model.report(error) }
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
