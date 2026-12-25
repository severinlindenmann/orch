import SwiftUI

private enum ShellSheet: String, Identifiable {
    case newTopic, addWorkspace
    var id: String { rawValue }
}

struct ChatsListView: View {
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    @Environment(AppModel.self) private var model
    @State private var deleting: ConversationID?
    @State private var query = ""
    /// What the results show (ORCH-4236): `query` once typing paused for `WorkspacesListRules.searchWait`, so a search over
    /// every chat does not run on each key. Clearing the field shows the list at once.
    @State private var searched = ""
    @State private var sheet: ShellSheet?
    @State private var showSettings = false
    /// Many workspaces (ORCH-3434 pick B): All / Needs your OK / Unread above the one list by time.
    @State private var filter: WorkspaceFilter = .all
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let _ = aliasRevision
        @Bindable var model = model
        NavigationStack(path: $model.path) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    header
                    ModelMessage()
                    searchField
                    NotificationBanner()
                    content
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
            .confirmDelete($deleting) { id in model.deleteChat(id) }
            // `-startTab settings` (tests, screenshots) and old callers that set `model.tab = .settings`.
            .task(id: model.tab) { if model.tab == .settings { model.tab = .chats; showSettings = true } }
            .navigationDestination(isPresented: $showSettings) { SettingsView().toolbar(.visible, for: .navigationBar).toolbar(.hidden, for: .tabBar) }
            .navigationDestination(for: ChatRoute.self) { route in
                Group {
                    switch route {
                    case .workspace(let id): WorkspaceView(workspaceId: id)
                    case .general(let id): ChatRoomView(workspaceId: id)
                    case .ticket(let ws, let ticket): TicketChatView(workspaceId: ws, ticketId: ticket)
                    case .starting(let ws, let id): ConversationView(id: .starting(workspace: ws, id: id))
                    case .info(let ws, let ticket):
                        ConversationInfoView(conversation: ticket.map { .topic(workspace: ws, ticket: $0) } ?? .general(workspace: ws))
                    case .group(let host, let id): GroupRoomView(key: GroupKey(host: host, id: id))
                    case .groupHistory: GroupHistoryView()
                    case .newChat: NewTopicScreen(workspaceId: nil)
                    case .newTopic(let ws): NewTopicScreen(workspaceId: ws)
                    case .space(let ws, let id): SpaceQuestionsView(workspaceId: ws, spaceId: id)
                    }
                }.toolbar({ if case .group = route { return Visibility.hidden }; return Visibility.visible }(), for: .navigationBar)
                .toolbar(.hidden, for: .tabBar)  // ORCH-3542: inside a chat the composer has the whole bottom
            }
            // An invitation opened while paired (ORCH-2127): the Add workspace confirmation, after an open New topic closes.
            .onChange(of: model.incomingInvite, initial: true) { _, _ in showIncomingInvite() }
            .onChange(of: sheet) { _, _ in showIncomingInvite() }
            .sheet(item: $sheet) { item in
                switch item {
                case .newTopic:
                    NewTopicScreen(workspaceId: nil, asSheet: true).presentationDetents([.large])
                case .addWorkspace:
                    AddWorkspaceView().presentationDetents([.medium, .large])
                }
            }
        }
    }

    private func showIncomingInvite() {
        guard model.incomingInvite != nil, sheet == nil, !model.addWorkspaceOpen else { return }
        sheet = .addWorkspace
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                NavigationLink { SettingsView().toolbar(.visible, for: .navigationBar).toolbar(.hidden, for: .tabBar) } label: {
                    Image(systemName: "gearshape").themeFont(20).foregroundStyle(Theme.muted).frame(width: 44, height: 44).contentShape(Rectangle())
                }.accessibilityIdentifier("settings-button").accessibilityLabel("Settings")
                Spacer(minLength: 0)
                Button { sheet = .newTopic } label: {
                    Image(systemName: "square.and.pencil").themeFont(22).foregroundStyle(Theme.brand).frame(width: 44, height: 44).contentShape(Rectangle())
                }.accessibilityIdentifier("new-chat").accessibilityLabel("New chat")
            }.buttonStyle(PressStyle())
            Text("Workspaces").themeFont(34, .bold).accessibilityAddTraits(.isHeader)
        }
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.muted).accessibilityHidden(true)
            TextField(WorkspacesListRules.searchPlaceholder, text: $query).themeFont(15)
                .textInputAutocapitalization(.never).autocorrectionDisabled().accessibilityIdentifier("chat-search")
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44) }
                    .foregroundStyle(Theme.muted).accessibilityLabel("Clear search")
            }
        }.padding(.horizontal, 14).frame(minHeight: 44).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    @ViewBuilder private var content: some View {
        if !WorkspacesListRules.isBlank(query), !WorkspacesListRules.isBlank(searched) {
            searchResults(ChatBuilder.search(searched, model.chatData, rows: model.chatRooms))
        } else if model.showsLoadingPlaceholder && model.message == nil {
            VStack(spacing: 0) {
                ForEach(0..<3, id: \.self) { _ in
                    HStack(spacing: 12) {
                        WorkspaceBadge(name: "Workspace")
                        VStack(alignment: .leading) { Text("Workspace name").themeFont(17, .semibold); Text("Latest message in this workspace").themeFont(15) }
                    }.padding(16)
                }
            }.frame(maxWidth: .infinity, alignment: .leading).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .skeleton(true).accessibilityHidden(true)
        } else if model.workspaceSummaries.isEmpty {
            VStack(spacing: 14) {
                Image(systemName: "bubble.left").themeFont(32).foregroundStyle(Theme.brand)
                    .frame(width: 70, height: 70).background(Theme.surface, in: RoundedRectangle(cornerRadius: 24))
                Text("No chats yet").themeFont(20, .semibold)
                Button("Add a workspace") { sheet = .addWorkspace }.buttonStyle(PrimaryButtonStyle())
            }.frame(maxWidth: .infinity).padding(.vertical, 50).accessibilityIdentifier("chats-empty")
        } else {
            let all = model.workspaceSummaries
            let slim = WorkspacesListRules.isMany(all.count)
            let active = slim ? filter : .all
            let shown = WorkspacesListRules.ordered(WorkspacesListRules.filtered(all, active))
            if slim { filterBar(all) }
            if shown.isEmpty {
                filterEmpty(active)
            } else {
                // Lazy (ORCH-3434): with 30 workspaces only the rows on screen are built and redrawn
                LazyVStack(spacing: 0) {
                    ForEach(shown) { summary in
                        workspaceRow(summary, slim: slim)
                        if summary.id != shown.last?.id { ShellDivider().padding(.leading, slim ? 64 : 76) }
                    }
                }
            }
            otherGroups
            HStack(spacing: 6) {
                Image(systemName: "lock").themeFont(13).accessibilityHidden(true)
                Text("Your chats stay on your own computers.").themeFont(13)
            }.foregroundStyle(Theme.muted).frame(maxWidth: .infinity).padding(.top, 18)
                .accessibilityElement(children: .combine).accessibilityIdentifier("workspaces-footer")
        }
    }

    /// Groups of a workspace that is not in the list above (they have no workspace screen to sit on).
    @ViewBuilder private var otherGroups: some View {
        let listed = Set(model.workspaceSummaries.map(\.id))
        let open = GroupRoomRules.withoutWorkspace(model.groups, workspaces: listed)
        let finished = GroupRoomRules.withoutWorkspace(model.groups, workspaces: listed, closed: true).count
        if !open.isEmpty {
            Eyebrow(text: "Groups").padding(.top, 12)
            ForEach(open, id: \.key) { GroupListRow(group: $0) }
        }
        if finished > 0 {
            NavigationLink(value: ChatRoute.groupHistory) {
                HStack(spacing: 12) {
                    Image(systemName: "checkmark.circle").themeFont(20).foregroundStyle(Theme.muted).frame(width: 24).accessibilityHidden(true)
                    Text("Finished groups").themeFont(17, .semibold)
                    Spacer()
                    Text("\(finished)").themeFont(15).foregroundStyle(Theme.muted)
                }.frame(minHeight: 44).padding(.vertical, 12).contentShape(Rectangle())
            }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
                .accessibilityIdentifier("group-history").accessibilityLabel("Finished groups").accessibilityValue("\(finished)")
        }
    }

    /// All 20 · Needs your OK 2 · Unread 3 (ORCH-3434 pick B): one tap filters the list, the count says what each holds.
    private func filterBar(_ all: [WorkspaceSummary]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(WorkspaceFilter.allCases) { f in
                    let on = filter == f
                    Button {
                        guard filter != f else { return }
                        model.haptic(.tick); filter = f
                    } label: {
                        Text(WorkspacesListRules.filterLabel(f, count: WorkspacesListRules.filtered(all, f).count))
                            .themeFont(15, on ? .semibold : .regular).lineLimit(1)
                            .foregroundStyle(on ? Theme.onBrand : Theme.text)
                            .padding(.horizontal, 14).frame(minHeight: 36)
                            .background(on ? Theme.brand : Color.clear, in: Capsule())
                            .overlay(Capsule().stroke(on ? Color.clear : Theme.borderStrong))
                            .frame(minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle())
                        .accessibilityLabel(WorkspacesListRules.filterLabel(f, count: WorkspacesListRules.filtered(all, f).count))
                        .accessibilityAddTraits(on ? .isSelected : [])
                        .accessibilityIdentifier("workspace-filter-\(f.rawValue)")
                }
            }
        }.accessibilityElement(children: .contain).accessibilityIdentifier("workspace-filters")
    }

    /// A filter with nothing in it: one line and the way back to all (no dead end).
    private func filterEmpty(_ f: WorkspaceFilter) -> some View {
        VStack(spacing: 12) {
            Text(WorkspacesListRules.emptyText(f)).themeFont(15).foregroundStyle(Theme.muted)
            Button("Show all") { model.haptic(.tick); filter = .all }.themeFont(15, .semibold).frame(minHeight: 44)
                .accessibilityIdentifier("workspace-filter-show-all")
        }.frame(maxWidth: .infinity).padding(.vertical, 32).accessibilityElement(children: .contain)
            .accessibilityIdentifier("workspace-filter-empty")
    }

    private func workspaceRow(_ summary: WorkspaceSummary, slim: Bool = false) -> some View {
        let name = WorkspaceAlias.name(for: summary.workspace)
        let now = MinuteClock.shared.now   // one shared clock, not one TimelineView per row (perf step 4)
        let line = WorkspacesListRules.preview(summary)
        let unreachable = WorkspacesListRules.unreachable(model.presence(of: summary.id, now: now), now: now)
        let muted = model.notificationsMuted(workspace: summary.id, now: now)
        return NavigationLink(value: ChatRoute.workspace(summary.id)) {
            HStack(alignment: .top, spacing: 14) {
                WorkspaceBadge(name: name, icon: summary.workspace.icon, color: summary.workspace.color, size: slim ? 40 : 52, lastSeen: .some(model.lastSeen(of: summary.id)), id: summary.id)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text(name).themeFont(17, .semibold).lineLimit(ChatsRowRules.titleLines(typeSize.isAccessibilitySize))
                        if muted { MutedIcon() }
                        Spacer(minLength: 4)
                        Text(ShellTime.short(summary.lastAt)).themeFont(13)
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
                MuteMenu(muted: summary.workspace.isMuted(now: now)) { mute in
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

    @ViewBuilder private func searchResults(_ result: ChatSearchResult) -> some View {
        // Workspaces by the name shown here (the phone's own name for it, else the workspace's), ORCH-3434
        let named = WorkspacesListRules.named(searched, model.workspaceSummaries) { WorkspaceAlias.name(for: $0.workspace) }
        let rooms = named + model.workspaceSummaries.filter { s in result.rooms.contains { $0.id == s.id } && !named.contains { $0.id == s.id } }
        let elsewhere = model.foundElsewhere(searched, shown: result)
        if result.isEmpty && rooms.isEmpty && elsewhere.isEmpty { Text(model.nothingFound(searched)).themeFont(14).foregroundStyle(Theme.muted).padding(.top, 20) }
        if !rooms.isEmpty {
            Eyebrow(text: "Workspaces")
            ForEach(rooms) { summary in workspaceRow(summary, slim: WorkspacesListRules.isMany(model.workspaceSummaries.count)) }
        }
        if !result.chats.isEmpty {
            Eyebrow(text: "Topics")
            ForEach(result.chats) { row in
                NavigationLink(value: ChatRoute.ticket(workspace: row.ticket.workspace, ticket: row.ticket.ticket ?? "")) {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(row.ticket.displayTitle).themeFont(16, .semibold)
                            Text([ShellTime.day(row.ticket.at), row.ticket.workspaceName, row.ticket.stateLine].filter { !$0.isEmpty }.joined(separator: " · ")).themeFont(13).foregroundStyle(Theme.muted)
                        }
                        Spacer(); ShellBadge(count: row.unread); ShellChevron()
                    }.orchCard()
                }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("ticket-\(row.ticket.workspace)|\(row.ticket.ticket ?? "")")
            }
        }
        OlderTicketsSection(query: searched, hits: elsewhere)
        if !result.messages.isEmpty {
            Eyebrow(text: "Messages")
            ForEach(result.messages) { hit in
                NavigationLink(value: hit.route) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(hit.who).themeFont(12, .semibold).foregroundStyle(Theme.brand)
                        Text(hit.text).themeFont(14).lineLimit(2)
                    }.orchCard()
                }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
            }
        }
    }
}


/// Chat list numbers, one meaning each: the row badge is unread messages (`WorkspaceSummary.unread`), the row's
/// "1 question" line is open questions (`openQuestions`), "Needs your OK · N" is conversations with an open question.
enum ChatsRowRules {
    /// Questions still waiting for an answer (not reviews, not "make a ticket" offers).
    static func openQuestions(_ questions: [Question], answers: [String: String], workspace: String? = nil) -> [Question] {
        questions.filter { !$0.isReview && !$0.isMakeTicket && answers[$0.id] == nil && (workspace == nil || $0.message.from == workspace) }
    }
    /// One entry per conversation (General or topic) with an open question: the oldest open question there.
    static func needsYou(_ questions: [Question], answers: [String: String]) -> [Question] {
        var seen = Set<String>()
        return openQuestions(questions, answers: answers)
            .sorted { $0.message.createdAt < $1.message.createdAt }
            .filter { seen.insert($0.message.from + "|" + ($0.message.ticket ?? "")).inserted }
    }
    static let pinnedLimit = 3
    /// The pinned "Needs your OK" section shows at most three; the rest sit behind "See all (n)".
    static func pinned(_ questions: [Question]) -> [Question] { Array(questions.prefix(pinnedLimit)) }
    /// Row titles: one line (tail cut) at default sizes, two at accessibility Dynamic Type sizes. Full title: Info.
    static func titleLines(_ accessibilitySize: Bool) -> Int { accessibilitySize ? 2 : 1 }
    /// Preview and detail lines: cut at default sizes, shown in full (no limit) at accessibility sizes so nothing is lost to "…".
    static func detailLines(_ accessibilitySize: Bool, _ normal: Int = 1) -> Int? { accessibilitySize ? nil : normal }
    /// Chat headers drop their subtitle (status, last seen) at accessibility sizes so the title stays readable; Info has it.
    static func showsHeaderSubtitle(_ accessibilitySize: Bool) -> Bool { !accessibilitySize }
    /// VoiceOver words for the amber needs-you count, kept apart from the unread badge ("3 unread").
    static func needsYouSpoken(_ count: Int) -> String? { count > 0 ? (count == 1 ? "1 question needs your OK" : "\(count) questions need your OK") : nil }
    /// The helper is busy on a topic (a "Working…" subtitle, like "typing…").
    static func isWorking(_ topics: [TopicSummary]) -> Bool {
        topics.contains { $0.status == .working && !$0.isStarting }
    }
    /// "1 question", "3 questions"; nil when none.
    static func questionLabel(_ count: Int) -> String? {
        count > 0 ? (count == 1 ? "1 question" : "\(count) questions") : nil
    }
    /// An unread reply wins over "Working…" (the spinner still shows the helper is busy).
    static func preview(_ text: String, starting: Bool = false, working: Bool = false, unread: Int = 0) -> String {
        if starting { return "Getting started…" }
        if working && unread == 0 { return "Working…" }
        return text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "No messages yet" : text
    }
}

/// The filters above a long Workspaces list (ORCH-3434 pick B, owner 8 Dec): one list by time, narrowed with one tap.
enum WorkspaceFilter: String, CaseIterable, Identifiable {
    case all, needsYou = "needs", unread
    var id: String { rawValue }
    var title: String {
        switch self { case .all: "All"; case .needsYou: "Needs your OK"; case .unread: "Unread" }
    }
}

/// The Workspaces list (draft A, owner 29 Nov): one row per workspace, newest activity first; the chats sit one tap
/// further, under the workspace. No Review rows, no ticket list here. From six workspaces on: slim rows and the
/// filters All / Needs your OK / Unread (ORCH-3434 pick B, owner 8 Dec).
enum WorkspacesListRules {
    struct Preview: Equatable { let title: String?; let text: String; let working: Bool }

    /// More than this many workspaces: slim one-line rows (10 fit on a screen) and the filters (ORCH-3434 pick B).
    /// With five or fewer the list looks as before.
    static let manyFrom = 6
    static func isMany(_ count: Int) -> Bool { count >= manyFrom }
    static let searchPlaceholder = "Search workspaces, chats, messages"
    /// ORCH-4236: the search runs once typing pauses this long.
    static let searchWait: Duration = .milliseconds(200)
    static func isBlank(_ query: String) -> Bool { query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    static let needsYouPrefix = "Needs your OK: "

    /// One piece of a row's line, in the order it is shown; the view only picks the colour.
    enum PreviewPart: Equatable { case needsYou(String), title(String), working(String), line(String) }
    /// "Needs your OK: " comes first on a row that waits, also when the newest line is in a topic and its title
    /// follows (ORCH-5517: the title used to replace the words).
    static func parts(_ line: Preview, needsYou: Bool) -> [PreviewPart] {
        var out: [PreviewPart] = needsYou ? [.needsYou(needsYouPrefix)] : []
        if let title = line.title { out.append(.title(title + ": ")) }
        out.append(line.working ? .working("working…") : .line(line.text))
        return out
    }

    static func filtered(_ summaries: [WorkspaceSummary], _ filter: WorkspaceFilter) -> [WorkspaceSummary] {
        switch filter {
        case .all: summaries
        case .needsYou: summaries.filter { $0.openQuestions > 0 }
        case .unread: summaries.filter { $0.unread > 0 }
        }
    }
    static func filterLabel(_ filter: WorkspaceFilter, count: Int) -> String { "\(filter.title) \(count)" }
    static func emptyText(_ filter: WorkspaceFilter) -> String {
        switch filter {
        case .all: "No workspaces yet."
        case .needsYou: "Nothing needs your OK."
        case .unread: "Everything is read."
        }
    }
    /// Search by the name the list shows (`name`), case and accent blind.
    static func named(_ query: String, _ summaries: [WorkspaceSummary], name: (WorkspaceSummary) -> String) -> [WorkspaceSummary] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return [] }
        return summaries.filter { name($0).range(of: q, options: [.caseInsensitive, .diacriticInsensitive]) != nil }
    }

    static func ordered(_ summaries: [WorkspaceSummary]) -> [WorkspaceSummary] {
        summaries.enumerated().sorted { a, b in
            let la = a.element.lastAt ?? "", lb = b.element.lastAt ?? ""
            return la != lb ? la > lb : a.offset < b.offset
        }.map(\.element)
    }

    /// The newest chat of the workspace: its title, then its last line ("working…" while the helper is busy and
    /// nothing is unread). "No chats yet" when the workspace has no message at all.
    static func preview(_ summary: WorkspaceSummary) -> Preview {
        let newest = summary.topics.filter { $0.lastAt != nil && $0.lastAt == summary.lastAt }.first
        if let topic = newest {
            let working = topic.status == .working && !topic.isStarting && topic.unread == 0
            let text = ChatsRowRules.preview(topic.lastLine, starting: topic.isStarting)
            return Preview(title: topic.title, text: text, working: working)
        }
        let line = summary.general.lastLine.trimmingCharacters(in: .whitespacesAndNewlines)
        return Preview(title: nil, text: line.isEmpty ? "No chats yet" : line, working: false)
    }

    /// Not seen for two hours: "Computer not reachable" (messages wait on the relay until it is back).
    static let unreachableAfter: TimeInterval = 2 * 60 * 60
    static func unreachable(_ presence: Presence, now: Date) -> Bool {
        if case .lastSeen(let d) = presence { return now.timeIntervalSince(d) > unreachableAfter }
        return false
    }
}
