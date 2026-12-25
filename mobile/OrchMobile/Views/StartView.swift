import SafariServices
import SwiftUI

/// The two places of the bottom bar (ORCH-3542, owner pick D1): Chats and Start.
enum MainTab: Hashable { case chats, start, inbox }

/// Start (ORCH-3542, owner picks D1 + S3): each workspace with its pinned pages and apps and its dashboard. A
/// dashboard opens in the in-app browser at the address the relay admin set; the person signs in there the normal
/// way (S3). Rules and the reach check are in StartRules.swift.
struct StartView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var reach: [String: DashboardReach] = [:]
    @State private var viewing: ArtifactItem?
    @State private var browsing: BrowserPage?
    /// Only the newest check writes its dots: an older, slower one never paints over it (ORCH-3999).
    @State private var checkRun = 0
    @State private var checkedAt: Date?
    /// Hidden (N) is open (ORCH-4525); closed whenever the app starts.
    @State private var awayOpen = false

    /// Only workspaces with a dashboard or a pinned page (ORCH-3999).
    private var rows: [StartRow] { StartRules.listed(StartRules.rows(model.workspaces)) }
    /// The ones the person hid, the same on every surface (ORCH-4525).
    private var away: [StartRow] { StartRules.away(StartRules.rows(model.workspaces)) }
    /// The workspaces whose dot is on the screen: the hint under the list explains only those.
    private var dotIds: Set<String> { Set((rows + (awayOpen ? away : [])).map(\.id)) }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Start").themeFont(34, .bold).accessibilityAddTraits(.isHeader).padding(.top, 8)
                    if model.workspaces.isEmpty {
                        Text("No workspaces yet. Add one in Settings.").themeFont(15).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("start-empty")
                    } else if rows.isEmpty && away.isEmpty {
                        Text(StartRules.empty).themeFont(15).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("start-empty")
                    }
                    TapProblemLine()
                    ForEach(rows) { row in hideable(row).transition(.opacity.combined(with: .move(edge: .leading))) }
                    if !away.isEmpty { awayList }
                    if StartRules.showsPrivateHint(reach.filter { dotIds.contains($0.key) }) {
                        Text(StartRules.privateHint).themeFont(13).foregroundStyle(Theme.muted)
                            .accessibilityIdentifier("start-private-hint")
                    }
                }.padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 24)
                    // a hidden card leaves and the ones under it close the gap
                    .animation(Motion.smooth(reduceMotion), value: rows.map(\.id))
                    .animation(Motion.smooth(reduceMotion), value: awayOpen)
                    .bannerMotion()
            }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.refresh(); Task { await checkAll() } }
            .task(id: (rows + away).compactMap(\.dashboard).map(\.absoluteString)) { await checkAll() }
            // ORCH-3999: checked again whenever Start shows, the app comes back, or the network changes (the private
            // network turned on after the first check left every dot on "not reachable")
            .onAppear { if checkedAt.map({ Date().timeIntervalSince($0) > 10 }) ?? true { Task { await checkAll() } } }
            .onChange(of: scenePhase) { _, phase in if phase == .active { Task { await checkAll() } } }
            .task {
                for await _ in NetworkChanges.stream() {
                    try? await Task.sleep(for: .seconds(1))   // the new route settles first
                    await checkAll()
                }
            }
            .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
            .sheet(item: $browsing) { InAppBrowser(url: $0.url).ignoresSafeArea() }
        }
    }

    /// A card with Hide behind a swipe to the left and a long press; an older relay keeps no hidden ones: no Hide.
    @ViewBuilder private func hideable(_ row: StartRow) -> some View {
        if row.hidden == nil { card(row) } else {
            card(row).swipeToHide(id: row.id) { setHidden(row, true) }
                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        }
    }

    private func setHidden(_ row: StartRow, _ hidden: Bool) { Task { await model.setHidden(row.id, hidden) } }

    /// Hidden (N) at the end of the list: closed, one tap opens it; Show brings a workspace back (ORCH-4525).
    private var awayList: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button { awayOpen.toggle() } label: {
                HStack(spacing: 8) {
                    Image(systemName: awayOpen ? "chevron.up" : "chevron.down").themeFont(12, .semibold)
                    Text(StartRules.awayTitle(away.count)).themeFont(15)
                    Spacer(minLength: 0)
                }.foregroundStyle(Theme.muted).frame(minHeight: 44).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(awayOpen ? "open" : "closed")
            .accessibilityIdentifier("start-hidden")
            if awayOpen {
                VStack(spacing: 0) {
                    ForEach(away) { row in
                        if row.id != away.first?.id { Divider().overlay(Theme.border) }
                        awayRow(row)
                    }
                }
                .padding(.horizontal, 14)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.border))
            }
        }
    }

    private func awayRow(_ row: StartRow) -> some View {
        let r = reach[row.id] ?? .checking
        return HStack(spacing: 12) {
            WorkspaceBadge(name: row.name, icon: row.icon, color: row.color, size: 32, id: row.id)
            if let url = row.dashboard {
                Button { browsing = BrowserPage(url: url) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(row.name).themeFont(16, .semibold).foregroundStyle(Theme.text).lineLimit(1)
                        HStack(spacing: 6) {
                            Circle().fill(r == .reachable ? Theme.online : Theme.muted).frame(width: 8, height: 8)
                            Text("Dashboard").themeFont(13)
                            Image(systemName: "chevron.right").themeFont(10, .semibold)
                        }.foregroundStyle(Theme.muted)
                    }.frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Open dashboard of \(row.name), \(r.label)")
            } else {
                Text(row.name).themeFont(16, .semibold).foregroundStyle(Theme.text).lineLimit(1)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            Button { setHidden(row, false) } label: {
                Text("Show").themeFont(15, .semibold).foregroundStyle(Theme.text)
                    .padding(.horizontal, 16).frame(minHeight: 44)
                    .overlay(Capsule().stroke(Theme.borderStrong)).contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Show \(row.name)")
            .accessibilityIdentifier("start-show-\(row.id)")
        }.padding(.vertical, 8)
    }

    /// One workspace (ORCH-3999 look): its name with the dashboard as one button on the same line, then its pinned
    /// pages two to a row. No empty line: a workspace with nothing to open is not listed.
    private func card(_ row: StartRow) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                WorkspaceBadge(name: row.name, icon: row.icon, color: row.color, size: 36, id: row.id)
                nameLine(row)
                Spacer(minLength: 8)
                if let url = row.dashboard { dashboardButton(row, url) }
            }
            if !row.tiles.isEmpty {
                LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible(), spacing: 8)], spacing: 8) {
                    ForEach(row.tiles) { tileButton($0) }
                }
            }
        }
        .padding(14)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(Theme.border))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("start-\(row.id)")
    }

    /// The name carries Hide for VoiceOver: the card itself is a group of buttons, not one element.
    @ViewBuilder private func nameLine(_ row: StartRow) -> some View {
        let name = Text(row.name).themeFont(18, .semibold).lineLimit(1).layoutPriority(1)
        if row.hidden == nil { name } else { name.accessibilityAction(named: "Hide") { setHidden(row, true) } }
    }

    /// The dashboard as a small button beside the name: a green dot when this phone gets there now, a grey one when
    /// not (the words are read out, the hint under the list says what grey means).
    private func dashboardButton(_ row: StartRow, _ url: URL) -> some View {
        let r = reach[row.id] ?? .checking
        return Button { browsing = BrowserPage(url: url) } label: {
            HStack(spacing: 6) {
                Circle().fill(r == .reachable ? Theme.online : Theme.muted).frame(width: 8, height: 8)
                Text("Dashboard").themeFont(15, .semibold).foregroundStyle(Theme.text).lineLimit(1)
                Image(systemName: "chevron.right").themeFont(12, .semibold).foregroundStyle(Theme.muted)
            }
            .padding(.horizontal, 12).frame(minHeight: 44)
            .background(Theme.surface2, in: Capsule())
            .overlay(Capsule().stroke(Theme.borderStrong))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Open dashboard of \(row.name), \(r.label)")
        .accessibilityIdentifier("start-dashboard-\(row.id)")
    }

    private func tileButton(_ t: StartTile) -> some View {
        Button { open(t) } label: {
            VStack(alignment: .leading, spacing: 8) {
                Image(systemName: t.symbol).themeFont(16).foregroundStyle(Theme.brand)
                    .frame(width: 30, height: 30)
                    .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                Text(t.title).themeFont(14).foregroundStyle(Theme.text).lineLimit(2).multilineTextAlignment(.leading)
            }
            .frame(maxWidth: .infinity, minHeight: 72, alignment: .topLeading)
            .padding(10)
            .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("\(t.title), \(t.kind == "file" ? "shared file" : "app")")
    }

    private func open(_ t: StartTile) {
        switch t.open {
        case .viewer(let url): viewing = ArtifactItem(id: t.id, title: t.title, kind: .html, url: url)
        case .browser(let url): browsing = BrowserPage(url: url)
        }
    }

    private func checkAll() async {
        checkRun += 1; checkedAt = Date()
        let run = checkRun
        let targets = (rows + away).compactMap { r in r.dashboard.map { (r.id, $0) } }
        await withTaskGroup(of: (String, DashboardReach).self) { group in
            for (id, url) in targets { group.addTask { (id, await DashboardProbe.shared.reach(url)) } }
            for await (id, r) in group where run == checkRun && r != .checking { reach[id] = r }
        }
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
