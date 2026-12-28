import SwiftUI

struct ChatHistoryView: View {
    let workspaceId: String
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var memo = DaysMemo()
    /// The sheet's own stack: a link to a ticket in an old message opens here, not unseen under the sheet.
    @State private var path: [ChatRoute] = []
    private var searching: Bool { !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    /// The chat's past days, worked out once per change and day: typing in the search never sorts the chat again.
    private final class DaysMemo {
        private var items: [ConvItem] = [], today: String?, days: [ChatDay.Day] = []
        func days(_ items: [ConvItem], today: String) -> [ChatDay.Day] {
            if today != self.today || items != self.items { self.items = items; self.today = today; days = ChatDay.split(items, today: today).past }
            return days
        }
    }

    /// With the archive on: its days (a search reads every past day). With it off: every past day.
    static func listed(_ days: [ChatDay.Day], cutoff: String?, searching: Bool) -> [ChatDay.Day] {
        guard let cutoff, !searching else { return days }
        return days.filter { $0.items.contains { GeneralArchive.isOld($0.at, cutoff) } }
    }

    var body: some View {
        NavigationStack(path: $path) {
            TimelineView(.everyMinute) { context in
                let today = ChatDay.key(for: context.date)
                let days = Self.listed(memo.days(model.conversationItems(.general(workspace: workspaceId)), today: today),
                                       cutoff: GeneralArchive.cutoff(days: model.archive.autoDays, now: context.date), searching: searching)
                let loading = model.hasOlderMessages && !model.olderFailed
                List {
                    Section("Days") {
                        switch ChatDay.find(days, query) {
                        case .noHistory where loading, .noMatch where loading: EmptyView()   // the row below says it
                        case .noHistory:
                            Text("Nothing here yet. Older messages of this chat show up here.")
                                .themeFont(15).foregroundStyle(Theme.muted).listRowBackground(Theme.bg)
                        case .noMatch(let term):
                            // The field's own ⓧ clears too; this button keeps one next action in view once the keyboard is gone.
                            VStack(alignment: .leading, spacing: 10) {
                                Text(ChatDay.noMatchText(term))
                                    .themeFont(15).foregroundStyle(Theme.muted)
                                    .accessibilityIdentifier("history-no-match")
                                // The 44pt frame sits inside the label: a frame around the Button pads the row but leaves the
                                // tappable area at the text's height, which fails the hit-region audit.
                                Button { query = "" } label: {
                                    Text("Clear search").frame(minWidth: 44, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                                }
                                .buttonStyle(.borderless).themeFont(15, .semibold).foregroundStyle(Theme.brand)
                                .accessibilityIdentifier("history-clear-search")
                            }.listRowBackground(Theme.bg)
                                .onAppear { AccessibilityNotification.Announcement(ChatDay.noMatchText(term)).post() }
                        case .days(let found):
                            ForEach(found.reversed(), id: \.day) { day in
                                // by value, like every link here: what is pushed any other way stays on top of `path`
                                NavigationLink(value: ChatRoute.generalDay(workspaceId, day: day.day)) {
                                    HStack(spacing: 14) {
                                        Image(systemName: "clock")
                                        VStack(alignment: .leading, spacing: 6) {
                                            Text(ChatDay.label(forDay: day.day, today: today)).themeFont(17, .semibold)
                                            Text("\(day.items.count) \(day.items.count == 1 ? "message" : "messages") · \(day.items.first?.preview ?? "")")
                                                .themeFont(13).foregroundStyle(Theme.muted).lineLimit(1)
                                        }
                                    }.padding(.vertical, 8)
                                }.listRowBackground(Theme.bg).accessibilityIdentifier("history-day-\(day.day)")
                            }
                        }
                        if loading { loadRow }
                    }
                    Section("Finished groups") {
                        let all = GroupRoomRules.rows(model.groups, closed: true).filter { $0.key.host == workspaceId }
                        let groups = ChatDay.searchTitles(all, query) { $0.title }
                        if all.isEmpty { Text("No finished groups yet.").foregroundStyle(Theme.muted).listRowBackground(Theme.bg) }
                        else if groups.isEmpty {
                            Text(ChatDay.noGroupMatchText(query.trimmingCharacters(in: .whitespacesAndNewlines)))
                                .themeFont(15).foregroundStyle(Theme.muted).listRowBackground(Theme.bg).accessibilityIdentifier("history-groups-no-match")
                        }
                        ForEach(groups, id: \.key) { group in
                            NavigationLink(value: ChatRoute.group(host: group.key.host, id: group.key.id)) {
                                Text("\(group.title) · finished \(ShellTime.day(group.messages.last?.at))")
                            }.listRowBackground(Theme.bg).accessibilityIdentifier(GroupListRow.rowID(group))
                        }
                    }
                }.listStyle(.plain).scrollContentBackground(.hidden).background(Theme.bg)
                    .accessibilityIdentifier("history-list")
            }
            .foregroundStyle(Theme.text).navigationTitle("Older messages").navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, prompt: "Search messages and groups")
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("Back to chat") { dismiss() } } }
            // A pushed group room links "From ticket ›" / "Open task ›" (and info) by ChatRoute value: this stack needs
            // the same destinations as the chats list, or those links do nothing here.
            .navigationDestination(for: ChatRoute.self) { route in
                switch route {
                case .ticket(let ws, let ticket): TicketChatView(workspaceId: ws, ticketId: ticket)
                case .info(let ws, let ticket):
                    ConversationInfoView(conversation: ticket.map { .topic(workspace: ws, ticket: $0) } ?? .general(workspace: ws))
                case .files(let ws, let ticket): ConversationInfoView(conversation: .topic(workspace: ws, ticket: ticket), mediaOnly: true, all: true)
                case .generalDay(let ws, let day):
                    ConversationView(id: .general(workspace: ws), historyDay: day, goToToday: { dismiss() })
                case .group(let host, let id): GroupRoomView(key: GroupKey(host: host, id: id))
                default: EmptyView()
                }
            }
        }.tint(Theme.brand).environment(\.openRoute, OpenRoute(tab: .chats, inSheet: true) { path.append($0) })
    }

    /// What this phone does not hold yet comes page by page while the end of the list shows, so a search ends only at the
    /// chat's beginning.
    private var loadRow: some View {
        HStack(spacing: 8) { ProgressView(); Text(searching ? "Searching older messages…" : "Loading older messages…") }
            .themeFont(15).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, minHeight: 44)
            .listRowBackground(Theme.bg).listRowSeparator(.hidden).accessibilityIdentifier("history-loading")
            .task(id: model.messagesNext) {
                while model.loadingOlder && !Task.isCancelled { try? await Task.sleep(for: .milliseconds(100)) }
                if !Task.isCancelled { await model.loadOlderMessages() }
            }
    }
}

struct ChatHelperLabel: View {
    let workspace: Workspace?
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0

    var body: some View {
        let _ = aliasRevision
        let name = workspace.map { WorkspaceAlias.name(for: $0) } ?? "Workspace"
        HStack(spacing: 7) {
            WorkspaceBadge(name: name, icon: workspace?.icon, color: workspace?.color, size: 22)
                .overlay(alignment: .bottomTrailing) {
                    Image(systemName: "sparkle").themeFont(9).foregroundStyle(Theme.brand).offset(x: 3, y: 3)
                }
            Text("\(name)").themeFont(13).foregroundStyle(Theme.muted)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.top, 6)
    }
}
