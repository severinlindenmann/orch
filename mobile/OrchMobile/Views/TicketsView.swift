import SwiftUI

/// The Tickets tab (ORCH-5923, owner's pick A on ORCH-5778 q3): pinned and recent tickets of all workspaces, one tap
/// opens one. Its search shows the phone's own tickets first and then the older ones from the computers.
struct TicketsView: View {
    @Environment(AppModel.self) private var model
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    /// Its own stack: Back from a ticket returns here.
    @State private var path: [ChatRoute] = []
    @State private var query = ""
    /// `query` once typing paused, as the Workspaces search does (ORCH-4236).
    @State private var searched = ""
    @State private var limit = TicketTabRules.recentStep

    var body: some View {
        let _ = aliasRevision
        NavigationStack(path: $path) {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    Text(TicketTabRules.title).themeFont(34, .bold).accessibilityAddTraits(.isHeader).padding(.top, 8)
                    ModelMessage()
                    searchField
                    if !WorkspacesListRules.isBlank(query), !WorkspacesListRules.isBlank(searched) { results } else { lists }
                }.padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 24)
            }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.refresh() }
            .task(id: query) {
                if WorkspacesListRules.isBlank(query) { searched = ""; return }
                try? await Task.sleep(for: WorkspacesListRules.searchWait)
                if !Task.isCancelled { searched = query }
            }
            .chatDestinations($path, tab: .tickets)
        }
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.muted).accessibilityHidden(true)
            TextField(TicketTabRules.searchPlaceholder, text: $query).themeFont(15)
                .textInputAutocapitalization(.never).autocorrectionDisabled().submitLabel(.search).accessibilityIdentifier("ticket-search")
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44) }
                    .foregroundStyle(Theme.muted).accessibilityLabel("Clear search")
            }
        }.padding(.horizontal, 14).frame(minHeight: 44).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    @ViewBuilder private var lists: some View {
        let pins = model.shownPins
        let recent = model.recentTickets(limit)
        if pins.isEmpty && recent.isEmpty {
            if model.showsLoadingPlaceholder {   // nothing is known yet: with a message above there is nothing more to say
                if model.message == nil { ProgressView().frame(maxWidth: .infinity).padding(.vertical, 40) }
            } else {
                Text(TicketTabRules.empty).themeFont(17).foregroundStyle(Theme.muted)
                    .frame(maxWidth: .infinity).padding(.vertical, 40).accessibilityIdentifier("tickets-empty")
            }
        }
        if !pins.isEmpty {
            Eyebrow(text: TicketTabRules.pinned)
            ForEach(pins) { pin in
                // the live ticket where the phone still has it, else the title kept with the pin
                let t = model.ticket(pin.workspace, pin.ticket)
                row(pin.workspace, pin.ticket, title: t?.displayTitle ?? pin.title, key: t?.key ?? pin.key, state: t.map(TicketTabRules.state) ?? "", section: "pinned",
                    forgotten: t == nil ? pin : nil)
            }
        }
        if !recent.isEmpty {
            Eyebrow(text: TicketTabRules.recent).padding(.top, pins.isEmpty ? 0 : 8)
            ForEach(recent, id: \.id) { t in
                row(t.workspace, t.ticket ?? "", title: t.displayTitle, key: t.key, state: TicketTabRules.state(t), time: ShellTime.short(t.at), section: "recent")
                    // the end of the list came on screen: the next ones follow, down to the oldest (ORCH-6217)
                    .onAppear { if t.id == recent.last?.id, recent.count == limit { limit += TicketTabRules.recentStep } }
            }
        }
    }

    @ViewBuilder private var results: some View {
        let result = ChatBuilder.search(searched, model.searchData, rows: model.chatRooms)
        let here = result.chats.filter { $0.ticket.ticket != nil }
        let elsewhere = model.foundElsewhere(searched, shown: result)
        if here.isEmpty && elsewhere.isEmpty { Text(model.nothingFound(searched)).themeFont(14).foregroundStyle(Theme.muted).padding(.top, 20) }
        if !here.isEmpty {
            Eyebrow(text: TicketTabRules.onThisPhone)
            ForEach(here) { r in
                row(r.ticket.workspace, r.ticket.ticket ?? "", title: r.ticket.displayTitle, key: r.ticket.key, state: TicketTabRules.state(r.ticket), time: ShellTime.short(r.ticket.at), section: "here")
            }
        }
        OlderTicketsSection(query: searched, hits: elsewhere) { hit in
            model.learnFound(hit)
            path.append(.ticket(workspace: hit.workspace, ticket: hit.ticket))
        }
    }

    private func row(_ workspace: String, _ ticket: String, title: String, key: String?, state: String, time: String = "", section: String, forgotten: PinnedTicket? = nil) -> some View {
        let pinned = model.isPinned(workspace, ticket)
        return Button {
            // a pinned ticket the phone let go of gets its short line back first, as a found one does
            if let forgotten { model.learnPin(forgotten) }
            path.append(.ticket(workspace: workspace, ticket: ticket))
        } label: {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).themeFont(16, .semibold).lineLimit(3)
                    Text(TicketTabRules.line(key: key, workspace: model.senderName(workspace), state: state, time: time)).themeFont(13).foregroundStyle(Theme.muted)
                }.multilineTextAlignment(.leading)
                Spacer(); ShellChevron()
            }.orchCard().contentShape(Rectangle())
        }
        .buttonStyle(PressStyle()).foregroundStyle(Theme.text)
        .contextMenu {
            Button(pinned ? TicketTabRules.unpin : TicketTabRules.pin, systemImage: pinned ? "pin.slash" : "pin") { model.togglePin(workspace, ticket) }
        }
        .accessibilityIdentifier("tickets-\(section)-\(workspace)|\(ticket)")
        // a row is another one in each section: without this it kept the search result's identifier once listed again
        .id("\(section)-\(workspace)|\(ticket)")
    }
}
