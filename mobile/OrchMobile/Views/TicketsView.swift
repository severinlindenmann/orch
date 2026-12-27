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
    @AppStorage(TicketFilter.defaultsKey) private var filter = TicketFilter.all
    @State private var newTicket = false
    @FocusState private var typing: Bool
    /// Moves at midnight, so Today and Yesterday stay true while the app is open.
    @State private var today = Date()
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let _ = aliasRevision
        NavigationStack(path: $path) {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 12) {
                    Text(TicketTabRules.title).themeFont(34, .bold).accessibilityAddTraits(.isHeader).padding(.top, 8)
                    ModelMessage()
                    searchField
                    if !WorkspacesListRules.isBlank(query), !WorkspacesListRules.isBlank(searched) { results } else { filterBar; lists }
                }.padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 88)   // the last row stays free of the button
            }
            .overlay(alignment: .bottomTrailing) { if !typing && query.isEmpty { newTicketButton } }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.refresh() }
            .onReceive(NotificationCenter.default.publisher(for: .NSCalendarDayChanged).receive(on: RunLoop.main)) { _ in today = Date() }
            .sheet(isPresented: $newTicket) {
                NewTopicScreen(workspaceId: nil, asSheet: true, open: { path.append($0) }).presentationDetents([.large])
            }
            .task(id: query) {
                if WorkspacesListRules.isBlank(query) { searched = ""; return }
                try? await Task.sleep(for: WorkspacesListRules.searchWait)
                if !Task.isCancelled { searched = query }
            }
            .chatDestinations($path, tab: .tickets)
        }
    }

    /// Starts a ticket from here, at the thumb (owner's pick on ORCH-6217): the same screen as in Workspaces.
    private var newTicketButton: some View {
        Button { newTicket = true } label: {
            Image(systemName: "square.and.pencil").themeFont(22).foregroundStyle(Theme.onBrand)
                .frame(width: 56, height: 56).background(Theme.brand, in: Circle()).contentShape(Circle())
                .shadow(color: Theme.bg.opacity(0.5), radius: 8, y: 4)
        }.buttonStyle(PressStyle()).padding(.trailing, 16).padding(.bottom, 12)
            .accessibilityLabel(TicketTabRules.newTicket).accessibilityIdentifier("tickets-new")
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.muted).accessibilityHidden(true)
            TextField(TicketTabRules.searchPlaceholder, text: $query).themeFont(15)
                .textInputAutocapitalization(.never).autocorrectionDisabled().submitLabel(.search).focused($typing).accessibilityIdentifier("ticket-search")
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44) }
                    .foregroundStyle(Theme.muted).accessibilityLabel("Clear search")
            }
        }.padding(.horizontal, 14).frame(minHeight: 44).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    private var filterBar: some View {
        ScrollViewReader { proxy in
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(TicketFilter.allCases) { f in
                        let on = filter == f
                        Button { filter = f; limit = TicketTabRules.recentStep } label: {
                            Text(f.title).themeFont(13, .semibold).foregroundStyle(on ? Theme.brand : Theme.muted).lineLimit(1)
                                .padding(.horizontal, 12).padding(.vertical, 6)
                                .overlay(Capsule().stroke(on ? Theme.brand : Theme.border, lineWidth: 1))
                                .frame(minHeight: 44).contentShape(Rectangle())
                        }.buttonStyle(PressStyle()).id(f)
                            .accessibilityAddTraits(on ? .isSelected : [])
                            .accessibilityIdentifier("tickets-filter-\(f.rawValue)")
                    }
                }.padding(.horizontal, 1)
            }
            .onAppear { proxy.scrollTo(filter) }   // a chosen one at the far end is on the screen at the next start
        }
    }

    @ViewBuilder private var lists: some View {
        let pins = model.shownPins
        let recent = model.recentTickets(limit, filter: filter)
        // a filter that matches nothing says so below the pinned ones
        let noMatch = recent.isEmpty && filter != .all && !model.showsLoadingPlaceholder
        if pins.isEmpty && recent.isEmpty && !noMatch {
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
                row(pin.workspace, pin.ticket, title: t?.displayTitle ?? pin.title, key: t?.key ?? pin.key, status: t.map { TopicStatus($0) }, time: ShellTime.short(t?.at), section: "pinned",
                    forgotten: t == nil ? pin : nil)
            }
        }
        if noMatch {
            Text(TicketFilter.empty).themeFont(17).foregroundStyle(Theme.muted)
                .frame(maxWidth: .infinity).padding(.vertical, 40).accessibilityIdentifier("tickets-filter-empty")
        }
        if !recent.isEmpty {
            let days = TicketTabRules.days(recent, now: max(today, Date()))
            ForEach(days) { day in
                Eyebrow(text: day.heading).accessibilityAddTraits(.isHeader).padding(.top, pins.isEmpty && day.id == days.first?.id ? 0 : 8)
                ForEach(day.tickets, id: \.id) { t in
                    row(t.workspace, t.ticket ?? "", title: t.displayTitle, key: t.key, status: TopicStatus(t), time: ShellTime.clock(t.at), section: "recent")
                        // the end of the list came on screen: the next ones follow, down to the oldest (ORCH-6217)
                        .onAppear { if t.id == recent.last?.id, recent.count == limit { limit += TicketTabRules.recentStep } }
                }
            }
        }
    }

    @ViewBuilder private var results: some View {
        let result = ChatBuilder.search(searched, model.searchData, rows: model.chatRooms)
        let here = result.chats.filter { $0.ticket.ticket != nil }
        let hidden = model.hiddenTicketHits(searched)
        let elsewhere = model.foundElsewhere(searched, shown: result, hidden: hidden, everywhere: true)
        if here.isEmpty && hidden.isEmpty && elsewhere.isEmpty { Text(model.nothingFound(searched)).themeFont(14).foregroundStyle(Theme.muted).padding(.top, 20) }
        if !here.isEmpty {
            Eyebrow(text: TicketTabRules.onThisPhone)
            ForEach(here) { r in
                row(r.ticket.workspace, r.ticket.ticket ?? "", title: r.ticket.displayTitle, key: r.ticket.key, status: TopicStatus(r.ticket), time: ShellTime.short(r.ticket.at), section: "here")
            }
        }
        if !hidden.isEmpty {
            Eyebrow(text: WorkspaceSwipeRules.hiddenMark)
            ForEach(hidden) { r in
                row(r.ticket.workspace, r.ticket.ticket ?? "", title: r.ticket.displayTitle, key: r.ticket.key, status: TopicStatus(r.ticket), time: ShellTime.short(r.ticket.at), section: "hidden")
            }
        }
        OlderTicketsSection(query: searched, hits: elsewhere, open: { hit in
            model.learnFound(hit)
            path.append(.ticket(workspace: hit.workspace, ticket: hit.ticket))
        }, everywhere: true)
    }

    private func row(_ workspace: String, _ ticket: String, title: String, key: String?, status: TopicStatus?, time: String = "", section: String, forgotten: PinnedTicket? = nil) -> some View {
        let pinned = model.isPinned(workspace, ticket)
        return Button {
            // a pinned ticket the phone let go of gets its short line back first, as a found one does
            if let forgotten { model.learnPin(forgotten) }
            path.append(.ticket(workspace: workspace, ticket: ticket))
        } label: {
            let large = typeSize.isAccessibilitySize   // no room beside the title: the time joins the line under it
            VStack(alignment: .leading, spacing: 4) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(title).themeFont(16, .semibold).lineLimit(3)
                    Spacer(minLength: 0)
                    if !large && !time.isEmpty { Text(time).themeFont(13).monospacedDigit().foregroundStyle(Theme.muted).fixedSize() }
                }
                Text(TicketTabRules.line(key: key, workspace: model.senderName(workspace), time: large ? time : "")).themeFont(13).foregroundStyle(Theme.muted)
                if let status {
                    HStack(spacing: 6) {
                        Circle().fill(status.tone).frame(width: 8, height: 8).accessibilityHidden(true)
                        Text(status.label).themeFont(13, .semibold).foregroundStyle(status.tone)
                    }
                }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading).orchCard().contentShape(Rectangle())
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
