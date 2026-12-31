import SafariServices
import SwiftUI

/// The places of the bottom bar.
enum MainTab: String, Hashable {
    case needs, tickets, chats, inbox
    static func first(_ defaults: UserDefaults) -> MainTab {
        let name = defaults.string(forKey: "startTab") ?? defaults.string(forKey: "homeTab") ?? ""
        return name == "settings" ? .chats : MainTab(rawValue: name) ?? .needs
    }
}

/// A workspace's dashboard and pinned pages in one row on its screen (ORCH-5922; they were the Start tab, ORCH-3542).
/// A dashboard opens in the in-app browser at the address the relay admin set; the person signs in there the normal
/// way. Rules and the reach check are in StartRules.swift. Nothing to open = no row.
struct PinnedPages: View {
    let row: StartRow
    @Environment(\.scenePhase) private var scenePhase
    @State private var reach = DashboardReach.checking
    @State private var viewing: ArtifactItem?
    @State private var browsing: BrowserPage?

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    if let url = row.dashboard { dashboardButton(url) }
                    ForEach(row.tiles) { tileButton($0) }
                }.padding(.horizontal, 16)
            }
            if StartRules.showsPrivateHint([row.id: reach]) {
                Text(StartRules.privateHint).themeFont(13).foregroundStyle(Theme.muted).padding(.horizontal, 16)
                    .accessibilityIdentifier("start-private-hint")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("start-\(row.id)")
        // ORCH-3999: checked again whenever the screen shows, the app comes back, or the network changes
        .task(id: row.dashboard?.absoluteString) { await check() }
        .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await check() } } }
        .task {
            for await _ in NetworkChanges.stream() {
                try? await Task.sleep(for: .seconds(1))   // the new route settles first
                await check()
            }
        }
        .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
        .sheet(item: $browsing) { InAppBrowser(url: $0.url).ignoresSafeArea() }
    }

    private func dashboardButton(_ url: URL) -> some View {
        Button { browsing = BrowserPage(url: url) } label: {
            chip {
                Circle().fill(reach == .reachable ? Theme.online : Theme.muted).frame(width: 8, height: 8)
                Text("Dashboard").themeFont(15, .semibold)
            }
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel("Open dashboard of \(row.name), \(reach.label)")
        .accessibilityIdentifier("start-dashboard-\(row.id)")
    }

    private func tileButton(_ t: StartTile) -> some View {
        Button { open(t) } label: {
            chip {
                Image(systemName: t.symbol).themeFont(13).foregroundStyle(Theme.brand)
                Text(t.title).themeFont(15)
            }
        }
        .buttonStyle(PressStyle())
        .accessibilityLabel("\(t.title), \(t.kind == "file" ? "shared file" : "app")")
    }

    private func chip(@ViewBuilder _ content: () -> some View) -> some View {
        HStack(spacing: 6) { content() }
            .foregroundStyle(Theme.text).lineLimit(1)
            .padding(.horizontal, 14).frame(minHeight: 44)
            .background(Theme.surface2, in: Capsule())
            .overlay(Capsule().stroke(Theme.borderStrong))
            .contentShape(Capsule())
    }

    private func open(_ t: StartTile) {
        switch t.open {
        case .viewer(let url): viewing = ArtifactItem(id: t.id, title: t.title, kind: .html, url: url)
        case .browser(let url): browsing = BrowserPage(url: url)
        }
    }

    private func check() async {
        guard let url = row.dashboard else { return }
        let result = await DashboardProbe.shared.reach(url)
        if result != .checking { reach = result }
    }
}

struct BrowserPage: Identifiable { let url: URL; var id: String { url.absoluteString } }

/// The in-app browser (Safari view): it keeps its own sign-in, so a dashboard signed in once stays signed in for the
/// session's 30 days from last use.
struct InAppBrowser: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> SFSafariViewController {
        let vc = SFSafariViewController(url: url)
        vc.preferredControlTintColor = UIColor(Theme.brand)
        vc.preferredBarTintColor = UIColor(Theme.bg)
        vc.dismissButtonStyle = .close
        return vc
    }
    func updateUIViewController(_ vc: SFSafariViewController, context: Context) {}
}
