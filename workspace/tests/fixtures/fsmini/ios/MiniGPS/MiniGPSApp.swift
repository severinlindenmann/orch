import SwiftUI

@main
struct MiniGPSApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(Tracker.shared)
                .tint(Color("Brick"))
        }
        .onChange(of: phase) { p in
            if p == .active { Tracker.shared.foreground() }
        }
    }
}

/// iOS relaunches the app in the background for a significant change, a
/// visit or a fence exit, with no window. The tracker must exist then too.
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        MainActor.assumeIsolated { Tracker.shared.start() }
        return true
    }
}

struct RootView: View {
    @EnvironmentObject private var tracker: Tracker
    /// A setup link that arrived from outside (a tapped link, another app).
    /// Never applied silently: anyone can make such a link, so the person
    /// confirms the server it would send their location to.
    @State private var linked: Setup?

    var body: some View {
        screens
            .onOpenURL { url in linked = Setup.parse(url.absoluteString) }
            .alert("Send your location to \(linked?.server.host ?? "")?",
                   isPresented: Binding(get: { linked != nil }, set: { if !$0 { linked = nil } }),
                   presenting: linked) { s in
                Button("Use this server") { tracker.apply(s) }
                Button("Cancel", role: .cancel) {}
            } message: { s in
                Text(s.display + "\n\n" + (tracker.setup.map { $0.server != s.server
                    ? "This replaces \($0.display). Points not sent yet are deleted."
                    : "This is the server already set up." }
                    ?? "Only do this if the link came from your own travel blog."))
            }
    }

    @ViewBuilder private var screens: some View {
        if tracker.setup == nil {
            NavigationStack { SetupView() }
        } else {
            TabView {
                NavigationStack { StatusView() }
                    .tabItem { Label("Status", systemImage: "location") }
                NavigationStack { AboutView() }
                    .tabItem { Label("About", systemImage: "info.circle") }
            }
        }
    }
}
