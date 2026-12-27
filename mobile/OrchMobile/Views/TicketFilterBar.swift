import SwiftUI

/// The filter on top of the Tickets page (ORCH-6353): All, Active, Needs you, and which workspaces. No setting beside it: the
/// last choice is there at the next start.
struct TicketFilterBar: View {
    @Environment(AppModel.self) private var model
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let _ = aliasRevision
        let all = model.shownWorkspaces
        VStack(alignment: .leading, spacing: 8) {
            // the switch of a Space's two parts (SpaceHead), here with three; one under the other with the largest letters
            let parts = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(spacing: 2)) : AnyLayout(HStackLayout(spacing: 2))
            parts { ForEach(TicketFilter.Show.allCases, id: \.self) { button($0) } }
                .padding(2).background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            if all.count > 1 { workspaceMenu(all) }
        }.accessibilityElement(children: .contain)
    }

    private func button(_ show: TicketFilter.Show) -> some View {
        let on = model.ticketFilter.show == show
        return Button { model.haptic(.tick); model.ticketFilter.show = show } label: {
            Text(show.words).themeFont(15, .semibold).frame(maxWidth: .infinity, minHeight: 44)
                .background(on ? Theme.surface3 : .clear, in: RoundedRectangle(cornerRadius: Theme.Radius.m - 2, style: .continuous))
                .contentShape(Rectangle())
        }.buttonStyle(PressStyle()).foregroundStyle(on ? Theme.text : Theme.muted)
            .accessibilityAddTraits(on ? .isSelected : []).accessibilityIdentifier("tickets-filter-\(show.rawValue)")
    }

    private func workspaceMenu(_ all: [Workspace]) -> some View {
        let names = Dictionary(all.map { ($0.id, WorkspaceAlias.name(for: $0)) }, uniquingKeysWith: { a, _ in a })
        let picked = model.ticketFilter.picked(Set(all.map(\.id)))
        let words = picked.isEmpty ? TicketFilter.allWorkspaces : TicketFindRules.names(picked.map { names[$0] ?? "" })
        return Menu {
            Button { model.ticketFilter.workspaces = [] } label: { item(TicketFilter.allWorkspaces, on: picked.isEmpty) }
            Divider()
            ForEach(all.sorted { (names[$0.id] ?? "").localizedCaseInsensitiveCompare(names[$1.id] ?? "") == .orderedAscending }) { w in
                Button { model.ticketFilter.toggle(w.id) } label: { item(names[w.id] ?? "", on: picked.contains(w.id)) }
            }
        } label: {
            HStack(spacing: 6) {
                Text(words).themeFont(15, .medium).lineLimit(typeSize.isAccessibilitySize ? 2 : 1).multilineTextAlignment(.leading)
                Image(systemName: "chevron.down").themeFont(12, .semibold).accessibilityHidden(true)
            }.foregroundStyle(picked.isEmpty ? Theme.muted : Theme.text).padding(.horizontal, 4).frame(minHeight: 44).contentShape(Rectangle())
        }
        .menuActionDismissBehavior(.disabled)   // several can be ticked in one go
        .accessibilityLabel("Workspaces").accessibilityValue(words).accessibilityIdentifier("tickets-filter-workspaces")
    }

    @ViewBuilder private func item(_ name: String, on: Bool) -> some View {
        if on { Label(name, systemImage: "checkmark") } else { Text(name) }
    }
}

/// "Mark as read" in the menu of a ticket (ORCH-6352). Its own view: whether anything is unread is only worked out when the
/// menu opens, not for every row of the list.
struct MarkReadItem: View {
    let chat: ConversationID
    let read: () -> Void
    @Environment(AppModel.self) private var model
    var body: some View {
        if model.canMarkAsRead(chat) { Button(NeedsYouRules.markRead, systemImage: "checkmark.message", action: read) }
    }
}
