import SwiftUI

struct AboutView: View {
    @EnvironmentObject private var tracker: Tracker
    @State private var confirmForget = false

    private var version: String {
        let i = Bundle.main.infoDictionary
        return "\(i?["CFBundleShortVersionString"] as? String ?? "?") (\(i?["CFBundleVersion"] as? String ?? "?"))"
    }

    var body: some View {
        List {
            Section {
                Text("Mini GPS sends where you are to your own fernscout-mini travel blog, and nothing else. It does not show a map and it does not read anything back.")
            }
            Section("How it saves battery") {
                bullet("Wakes up on its own only when you have moved about 500\u{00A0}m or arrived somewhere.")
                bullet("Uses GPS only while you move, at about 100\u{00A0}m accuracy.")
                bullet("When you stop, GPS turns off until you leave a 150\u{00A0}m circle.")
                bullet("Sends in batches at most every 30 minutes. Anything not sent is kept and tried again for 7 days.")
            }
            Section("Server") {
                LabeledContent("Address", value: tracker.setup?.server.absoluteString ?? "-")
                LabeledContent("Key", value: "Stored in the Keychain")
                Button("Forget this server", role: .destructive) { confirmForget = true }
            }
            Section {
                LabeledContent("Version", value: version)
                LabeledContent("Licence", value: "MIT")
            }
        }
        .navigationTitle("About")
        .confirmationDialog("Forget this server?", isPresented: $confirmForget, titleVisibility: .visible) {
            Button("Forget and stop recording", role: .destructive) { tracker.forget() }
        } message: {
            Text("Recording stops until you scan a setup code again. Points not sent yet are deleted.")
        }
    }

    private func bullet(_ s: String) -> some View {
        Text(s).font(.subheadline)
    }
}
