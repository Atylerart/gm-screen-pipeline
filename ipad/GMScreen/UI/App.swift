import SwiftUI

@main
struct GMScreenApp: App {
    @StateObject private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .preferredColorScheme(.dark)
                .tint(.indigo)
                .onOpenURL { model.receive($0) }          // a drawing shared from Procreate or Files
                .alert("GM's Screen", isPresented: $model.hasProblem) {
                    Button("OK", role: .cancel) {}
                } message: {
                    Text(model.problem)
                }
        }
    }
}

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        if let session = model.session {
            ProjectView(session: session).id(session.id)
        } else {
            HomeView()
        }
    }
}
