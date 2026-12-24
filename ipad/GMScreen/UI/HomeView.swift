import SwiftUI

/// Recent projects, and opening or making one. The Files picker is where the person chooses the storage.
struct HomeView: View {
    @EnvironmentObject private var model: AppModel
    @State private var picking = false
    @State private var creating = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Button { picking = true } label: { Label("Open Project Folder", systemImage: "folder") }
                        .fileImporter(isPresented: $picking, allowedContentTypes: [.folder]) { result in
                            if case .success(let url) = result { model.open(folder: url) }
                            if case .failure(let error) = result { model.report(error) }
                        }
                    Button { creating = true } label: { Label("New Project", systemImage: "plus") }
                } footer: {
                    Text("A project is one folder. It can be on this iPad, in iCloud Drive or another drive in Files, "
                         + "or a folder your PC shares on the network (Files > ••• > Connect to Server).")
                }
                if !model.recents.isEmpty {
                    Section("Recent") {
                        ForEach(model.recents) { r in
                            Button { model.open(r) } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(r.name).font(.headline)
                                    Text(r.place).font(.subheadline).foregroundStyle(.secondary)
                                }
                            }
                            .foregroundStyle(.primary)
                            .swipeActions { Button("Remove from List") { model.forget(r) } }
                        }
                    }
                }
            }
            .navigationTitle("GM's Screen")
            .disabled(model.opening)
            .overlay { if model.opening { ProgressView("Opening…") } }
            .sheet(isPresented: $creating) { NewProjectView() }
        }
    }
}

private struct NewProjectView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var name = ""
    @State private var picking = false

    private var clean: String { name.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Project name", text: $name).autocorrectionDisabled()
                } footer: {
                    if !clean.isEmpty, let p = Project.projectNameProblem(clean) { Text(p).foregroundStyle(.red) }
                }
                Section {
                    Button("Choose Where to Save…") { picking = true }
                        .disabled(Project.projectNameProblem(clean) != nil)
                        .fileImporter(isPresented: $picking, allowedContentTypes: [.folder]) { result in
                            if case .success(let url) = result {
                                dismiss()
                                model.create(named: clean, in: url)
                            }
                        }
                } footer: {
                    Text("Pick a folder on this iPad, in iCloud Drive or another drive. The project gets its own folder "
                         + "inside it.")
                }
            }
            .navigationTitle("New Project")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
    }
}
