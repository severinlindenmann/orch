import SwiftUI

/// One workspace in the list, as values (ORCH-4238): a row is built again only when what it shows changed, so a read
/// mark or a new message in one workspace leaves the other rows alone. Its dot reads the last contact by itself.
struct WorkspaceListRow: View, Equatable {
    let summary: WorkspaceSummary
    let slim: Bool
    let name: String
    let time: String
    let unreachable: Bool
    /// The bell next to the name, and what the long-press menu offers.
    let muted: Bool
    let menuMuted: Bool
    @Environment(AppModel.self) private var model
    @Environment(\.dynamicTypeSize) private var typeSize

    nonisolated static func == (a: WorkspaceListRow, b: WorkspaceListRow) -> Bool {
        let parts: [(String, Bool)] = [("slim", a.slim == b.slim), ("name", a.name == b.name), ("time", a.time == b.time),
            ("unreachable", a.unreachable == b.unreachable), ("muted", a.muted == b.muted), ("menuMuted", a.menuMuted == b.menuMuted),
            ("workspace", a.summary.workspace == b.summary.workspace), ("presence", a.summary.presence == b.summary.presence),
            ("general", a.summary.general == b.summary.general), ("topics", a.summary.topics == b.summary.topics),
            ("open", a.summary.openQuestions == b.summary.openQuestions), ("lastAt", a.summary.lastAt == b.summary.lastAt)]
        print("ROWDEBUG == \(a.summary.id) \(b.summary.id) differs: \(parts.filter { !$0.1 }.map(\.0))")
        return parts.allSatisfy(\.1)
    }

    var body: some View {
        let _ = PerfCount.add(.listRow)
        let _ = print("ROWDEBUG body \(summary.id)")
        let _ = Self._printChanges()
        let line = WorkspacesListRules.preview(summary)
        return NavigationLink(value: ChatRoute.workspace(summary.id)) {
            HStack(alignment: .top, spacing: 14) {
                LiveWorkspaceBadge(name: name, workspace: summary.workspace, size: slim ? 40 : 52)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(name).themeFont(17, .semibold).lineLimit(ChatsRowRules.titleLines(typeSize.isAccessibilitySize))
                        if muted { MutedIcon() }
                        Spacer(minLength: 4)
                        Text(time).themeFont(13)
                            .foregroundStyle(summary.unread > 0 ? Theme.brand : Theme.muted).lineLimit(1).minimumScaleFactor(0.8)
                    }
                    HStack(alignment: .top, spacing: 8) {
                        VStack(alignment: .leading, spacing: 2) {
                            if unreachable {
                                Label("Computer not reachable", systemImage: "wifi.slash").themeFont(15).foregroundStyle(Theme.warn)
                                    .labelStyle(.titleAndIcon).accessibilityElement(children: .combine).accessibilityIdentifier("unreachable-\(summary.id)")
                            }
                            previewText(line, needsYou: slim && summary.openQuestions > 0)
                                .lineLimit(unreachable || slim ? 1 : ChatsRowRules.detailLines(typeSize.isAccessibilitySize, 2))
                        }.frame(maxWidth: .infinity, alignment: .leading)
                        ShellBadge(count: summary.unread, muted: muted).padding(.top, 2)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).multilineTextAlignment(.leading)
            }.padding(.vertical, slim ? 8 : 12).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("room-\(summary.id)")
            .contextMenu {
                MuteMenu(muted: menuMuted) { mute in
                    Task { await model.setMute(summary.id, mute) }
                }
            }
            .accessibilityValue(slim && summary.openQuestions > 0 ? (ChatsRowRules.needsYouSpoken(summary.openQuestions) ?? "") : "")
    }

    /// "Mini GPS: App Store release: working…": the chat title bright, the line muted, "working…" in the brand colour.
    private func previewText(_ line: WorkspacesListRules.Preview, needsYou: Bool = false) -> Text {
        WorkspacesListRules.parts(line, needsYou: needsYou).reduce(Text("")) { out, part in
            switch part {
            case .needsYou(let words): out + Text(words).foregroundColor(Theme.warn)
            case .title(let words): out + Text(words).foregroundColor(Theme.text)
            case .working(let words): out + Text(words).foregroundColor(Theme.brand)
            case .line(let words): out + Text(words).foregroundColor(Theme.muted)
            }
        }
    }
}

/// The badge with its online dot, reading the last contact itself: it moves with every poll (ORCH-4238).
private struct LiveWorkspaceBadge: View {
    let name: String
    let workspace: Workspace
    let size: CGFloat
    @Environment(AppModel.self) private var model

    var body: some View {
        WorkspaceBadge(name: name, icon: workspace.icon, color: workspace.color, size: size,
                       lastSeen: .some(model.lastSeen(of: workspace.id)), id: workspace.id)
    }
}
