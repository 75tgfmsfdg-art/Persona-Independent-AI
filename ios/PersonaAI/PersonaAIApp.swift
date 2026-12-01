import SwiftUI
import UIKit

@main
struct PersonaAIApp: App {
    @StateObject private var model = PersonaModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(model)
                .onChange(of: scenePhase) { _, phase in
                    model.sceneChanged(phase)
                }
        }
    }
}
