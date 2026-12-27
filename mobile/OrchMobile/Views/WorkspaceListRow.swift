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
    /// The questions here not marked as read (ORCH-6352): "Needs your OK". `canRead`: Read all has something to do.
    let asking: Int
    let canRead: Bool
    /// The newest chat that waits, without those marked as read.
    let waiting: WorkspacesListRules.Preview?
    /// Read all and Hide on this phone (ORCH-6215): behind a swipe to the left, and in the long-press menu.
    let readAll: () -> Void
    let hide: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.dynamicTypeSize) private var typeSize

    nonisolated static func == (a: WorkspaceListRow, b: WorkspaceListRow) -> Bool {
        a.slim == b.slim && a.name == b.name && a.time == b.time && a.unreachable == b.unreachable
            && a.muted == b.muted && a.menuMuted == b.menuMuted && a.asking == b.asking && a.canRead == b.canRead && a.waiting == b.waiting && a.summary == b.summary
    }

    var body: some View {
        let _ = PerfCount.add(.listRow)
        let asks = slim && asking > 0
        let line = (asks ? waiting : nil) ?? WorkspacesListRules.preview(summary)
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
                            // Reads the last contact itself, like the badge: the row is not built again for it
                            WhenAway(workspace: summary.id) { _ in previewText(line, needsYou: asks, away: true) }
                                here: { previewText(line, needsYou: asks) }
                                .lineLimit(unreachable || slim ? 1 : ChatsRowRules.detailLines(typeSize.isAccessibilitySize, 2))
                        }.frame(maxWidth: .infinity, alignment: .leading)
                        ShellBadge(count: summary.unread, muted: muted).padding(.top, 2)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading).multilineTextAlignment(.leading)
            }.padding(.vertical, slim ? 8 : 12).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("room-\(summary.id)")
            .swipeRowActions(actions, over: Theme.bg)
            .contextMenu {
                ForEach(actions) { action in Button(action.words, systemImage: action.symbol, action: action.run) }
                MuteMenu(muted: menuMuted) { mute in
                    Task { await model.setMute(summary.id, mute) }
                }
            }
            .accessibilityValue(slim && asking > 0 ? (ChatsRowRules.needsYouSpoken(asking) ?? "") : "")
    }

    /// Read all only while something is unread or on Needs you: no button that does nothing.
    private var actions: [SwipeRowAction] {
        let hideIt = SwipeRowAction(title: WorkspaceSwipeRules.hide, symbol: "eye.slash", spoken: WorkspaceSwipeRules.hideHere, quiet: true, run: hide)
        return canRead ? [SwipeRowAction(title: WorkspaceSwipeRules.readAll, symbol: "checkmark.message", run: readAll), hideIt] : [hideIt]
    }

    /// "Mini GPS: App Store release: working…": the chat title bright, the line muted, "working…" in the brand colour.
    private func previewText(_ line: WorkspacesListRules.Preview, needsYou: Bool, away: Bool = false) -> Text {
        WorkspacesListRules.parts(line, needsYou: needsYou, away: away).reduce(Text("")) { out, part in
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
