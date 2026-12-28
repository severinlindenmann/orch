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
    @State private var toast: ArchiveToast?
    @State private var hiddenOpen = false
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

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
                    .bannerMotion()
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
            .archiveToast($toast)
            // `-startTab settings` (tests, screenshots) and old callers that set `model.tab = .settings`.
            .task(id: model.tab) { if model.tab == .settings { model.tab = .chats; showSettings = true } }
            .navigationDestination(isPresented: $showSettings) { SettingsView().toolbar(.visible, for: .navigationBar).toolbar(.hidden, for: .tabBar) }
            .chatDestinations($model.path, tab: .chats)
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
                    Image(systemName: "gearshape").themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.muted).frame(width: 44, height: 44).contentShape(Rectangle())
                }.accessibilityIdentifier("settings-button").accessibilityLabel("Settings")
                Spacer(minLength: 0)
                Button { sheet = .newTopic } label: {
                    Image(systemName: "square.and.pencil").themeFont(22).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.brand).frame(width: 44, height: 44).contentShape(Rectangle())
                }.accessibilityIdentifier("new-chat").accessibilityLabel("New ticket")
            }.buttonStyle(PressStyle())
            ScreenTitle("Workspaces").accessibilityAddTraits(.isHeader)
        }
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.muted).accessibilityHidden(true)
            TextField(WorkspacesListRules.searchPlaceholder, text: $query).themeFont(15)
                .textInputAutocapitalization(.never).autocorrectionDisabled().submitLabel(.search).accessibilityIdentifier("chat-search")
            if !query.isEmpty {
                Button { query = "" } label: { Image(systemName: "xmark.circle.fill").frame(width: 44, height: 44) }
                    .foregroundStyle(Theme.muted).accessibilityLabel("Clear search")
            }
        }.padding(.horizontal, 14).frame(minHeight: 44).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
    }

    @ViewBuilder private var content: some View {
        if !WorkspacesListRules.isBlank(query), !WorkspacesListRules.isBlank(searched) {
            searchResults(ChatBuilder.search(searched, model.searchData, rows: model.chatRooms,
                                             generalCutoff: GeneralArchive.cutoff(days: model.archive.autoDays, now: Date())))
        } else if model.showsLoadingPlaceholder {
            // nothing is known yet: with a message above there is nothing more to say
            if model.message == nil { VStack(spacing: 0) {
                ForEach(0..<3, id: \.self) { _ in
                    HStack(spacing: 12) {
                        WorkspaceBadge(name: "Workspace")
                        VStack(alignment: .leading) { Text("Workspace name").themeFont(17, .semibold); Text("Latest message in this workspace").themeFont(15) }
                    }.padding(16)
                }
            }.frame(maxWidth: .infinity, alignment: .leading).background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
                .skeleton(true).accessibilityHidden(true) }
        } else if model.workspaceSummaries.isEmpty && !model.hiddenWorkspaces.isEmpty {
            Text(WorkspaceSwipeRules.allHidden).themeFont(17).foregroundStyle(Theme.muted).frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 12).accessibilityIdentifier("workspaces-all-hidden")
            hiddenLine(open: true)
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
            let shown = WorkspacesListRules.ordered(all)
            // Lazy (ORCH-3434): with 30 workspaces only the rows on screen are built and redrawn
            let needs = model.needsSplit
            LazyVStack(spacing: 0) {
                ForEach(shown) { summary in
                    workspaceRow(summary, slim: slim, needs: needs)
                    if summary.id != shown.last?.id { ShellDivider().padding(.leading, slim ? 64 : 76) }
                }
            }.animation(Motion.smooth(reduceMotion), value: shown.map(\.id))
            otherGroups
            hiddenLine(open: hiddenOpen)
            HStack(spacing: 6) {
                Image(systemName: "lock").themeFont(13).accessibilityHidden(true)
                Text("Your chats stay on your own computers.").themeFont(13)
            }.foregroundStyle(Theme.muted).frame(maxWidth: .infinity).padding(.top, 18)
                .accessibilityElement(children: .combine).accessibilityIdentifier("workspaces-footer")
        }
    }

    /// Groups of a workspace that is not in the list above (they have no workspace screen to sit on).
    @ViewBuilder private var otherGroups: some View {
        let listed = Set(model.allWorkspaceSummaries.map(\.id))   // a hidden workspace's groups are hidden with it
        let open = GroupRoomRules.withoutWorkspace(model.groups, workspaces: listed)
        let finished = GroupRoomRules.withoutWorkspace(model.groups, workspaces: listed, closed: true).count
        if !open.isEmpty {
            Eyebrow(text: "Groups").padding(.top, 12)
            ForEach(open, id: \.key) { GroupListRow(group: $0) }
        }
        if finished > 0 {
            NavigationLink(value: ChatRoute.groupHistory) {
                HStack(spacing: 12) {
                    Image(systemName: "checkmark.circle").themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.muted).frame(width: 24).accessibilityHidden(true)
                    Text("Finished groups").themeFont(17, .semibold)
                    Spacer()
                    Text("\(finished)").themeFont(15).foregroundStyle(Theme.muted)
                }.frame(minHeight: 44).padding(.vertical, 12).contentShape(Rectangle())
            }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
                .accessibilityIdentifier("group-history").accessibilityLabel("Finished groups").accessibilityValue("\(finished)")
        }
    }

    /// The row's values are worked out here; the row itself is built again only when one of them changed.
    private func workspaceRow(_ summary: WorkspaceSummary, slim: Bool, needs: (left: NeedsYouRules.List, read: NeedsYouRules.List)) -> some View {
        let now = MinuteClock.shared.now   // one shared clock, not one TimelineView per row (perf step 4)
        let left = needs.left.of(summary.id), read = needs.read.of(summary.id)
        return WorkspaceListRow(summary: summary, slim: slim, name: WorkspaceAlias.name(for: summary.workspace),
                                time: ShellTime.short(summary.lastAt),
                                unreachable: WorkspacesListRules.unreachable(model.presence(of: summary.id, now: now), now: now),
                                away: model.away(summary.id, now: now) != nil,
                                muted: model.notificationsMuted(workspace: summary.id, now: now),
                                menuMuted: summary.workspace.isMuted(now: now),
                                asking: WorkspacesListRules.asking(left), canRead: summary.unread > 0 || left.count > 0,
                                waiting: WorkspacesListRules.waiting(summary, read: read.tickets.subtracting(left.tickets)),
                                readAll: { readAll(summary) }, hide: { hide(summary) })
            .steady()
    }

    private func readAll(_ summary: WorkspaceSummary) {
        guard model.readAll(summary.id) else { return }
        say(WorkspaceSwipeRules.readDone(WorkspaceAlias.name(for: summary.workspace))) { model.undoReadAll() }
    }
    private func hide(_ summary: WorkspaceSummary) {
        withAnimation(Motion.smooth(reduceMotion)) { model.hideHere(summary.id) }
        say(WorkspaceSwipeRules.hideDone(WorkspaceAlias.name(for: summary.workspace))) { show(summary.id) }
    }
    private func show(_ id: String) { withAnimation(Motion.smooth(reduceMotion)) { model.showHere(id) } }
    private func say(_ text: String, undo: @escaping () -> Void) {
        toast = ArchiveToast(text: text, undo: undo, kind: "workspace")
        model.showAnnouncement(text)
    }

    /// The way back: a quiet line at the end of the list, with the hidden ones and what hiding does behind a tap.
    @ViewBuilder private func hiddenLine(open: Bool) -> some View {
        let hidden = model.hiddenWorkspaces
        if !hidden.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                if !model.workspaceSummaries.isEmpty {
                    Button { withAnimation(Motion.smooth(reduceMotion)) { hiddenOpen.toggle() } } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "eye.slash").themeFont(17).frame(width: 24).accessibilityHidden(true)
                            Text(WorkspaceSwipeRules.line(hidden.count)).themeFont(15)
                            Spacer(minLength: 8)
                            Image(systemName: "chevron.down").themeFont(13, .semibold).rotationEffect(.degrees(open ? 180 : 0)).accessibilityHidden(true)
                        }.foregroundStyle(Theme.muted).frame(minHeight: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).accessibilityIdentifier("hidden-line").accessibilityValue(open ? "Open" : "Closed")
                }
                if open {
                    ForEach(hidden) { w in
                        let name = WorkspaceAlias.name(for: w)
                        HStack(spacing: 14) {
                            WorkspaceBadge(name: name, icon: w.icon, color: w.color, size: 40)
                            Text(name).themeFont(17).lineLimit(ChatsRowRules.titleLines(typeSize.isAccessibilitySize)).frame(maxWidth: .infinity, alignment: .leading)
                            Button { show(w.id) } label: {
                                Text(WorkspaceSwipeRules.show).themeFont(15, .semibold).foregroundStyle(Theme.brand)
                                    .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
                            }.buttonStyle(PressStyle()).accessibilityLabel("\(WorkspaceSwipeRules.show) \(name)").accessibilityIdentifier("show-\(w.id)")
                        }.padding(.vertical, 6)
                    }
                    Text(WorkspaceSwipeRules.explain).themeFont(13).foregroundStyle(Theme.muted).padding(.top, 6)
                        .accessibilityIdentifier("hidden-explain")
                }
            }.padding(.top, 8)
        }
    }

    @ViewBuilder private func searchResults(_ result: ChatSearchResult) -> some View {
        // Workspaces by the name shown here (the phone's own name for it, else the workspace's), ORCH-3434
        let named = WorkspacesListRules.named(searched, model.workspaceSummaries) { WorkspaceAlias.name(for: $0.workspace) }
        let rooms = named + model.workspaceSummaries.filter { s in result.rooms.contains { $0.id == s.id } && !named.contains { $0.id == s.id } }
        let elsewhere = model.foundElsewhere(searched, shown: result)
        if result.isEmpty && rooms.isEmpty && elsewhere.isEmpty { Text(model.nothingFound(searched)).themeFont(14).foregroundStyle(Theme.muted).padding(.top, 20) }
        if !rooms.isEmpty {
            let needs = model.needsSplit
            Eyebrow(text: "Workspaces")
            ForEach(rooms) { summary in workspaceRow(summary, slim: WorkspacesListRules.isMany(model.workspaceSummaries.count), needs: needs) }
        }
        if !result.chats.isEmpty {
            Eyebrow(text: "Tickets")
            LazyVStack(alignment: .leading, spacing: 12) { ForEach(result.chats) { row in
                NavigationLink(value: ChatRoute.ticket(workspace: row.ticket.workspace, ticket: row.ticket.ticket ?? "")) {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(row.ticket.displayTitle).themeFont(16, .semibold)
                            Text([ShellTime.heading(row.ticket.at), row.ticket.workspaceName, row.ticket.stateLine].filter { !$0.isEmpty }.joined(separator: " · ")).themeFont(13).foregroundStyle(Theme.muted)
                        }
                        Spacer(); ShellBadge(count: model.unread(.topic(workspace: row.ticket.workspace, ticket: row.ticket.ticket ?? ""))); ShellChevron()
                    }.orchCard()
                }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
                    .accessibilityIdentifier("ticket-\(row.ticket.workspace)|\(row.ticket.ticket ?? "")")
            } }
        }
        OlderTicketsSection(query: searched, hits: elsewhere)
        if !result.messages.isEmpty {
            Eyebrow(text: "Messages")
            // Lazy (ORCH-6217): a common word is in thousands of messages; only the rows on screen are built
            LazyVStack(alignment: .leading, spacing: 12) { ForEach(result.messages) { hit in
                NavigationLink(value: hit.route) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text([hit.who, ShellTime.short(hit.at)].filter { !$0.isEmpty }.joined(separator: " · ")).themeFont(12, .semibold).foregroundStyle(Theme.brand)
                        Text(hit.text).themeFont(14).lineLimit(2)
                    }.orchCard()
                }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
            } }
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

/// The Workspaces list (draft A, owner 29 Nov): one row per workspace, newest activity first; the chats sit one tap
/// further, under the workspace. No Review rows, no ticket list here. From six workspaces on: slim rows (ORCH-3434);
/// what waits for the person is on Needs you (ORCH-5922, which replaced the filters).
enum WorkspacesListRules {
    struct Preview: Equatable { let title: String?; let text: String; let working: Bool }

    /// More than this many workspaces: slim one-line rows (10 fit on a screen).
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

    /// Search by the name the list shows (`name`), case and accent blind.
    static func named(_ query: String, _ summaries: [WorkspaceSummary], name: (WorkspaceSummary) -> String) -> [WorkspaceSummary] {
        let words = SearchWords(query)
        return summaries.filter { words.match(name($0)) }
    }

    static func ordered(_ summaries: [WorkspaceSummary]) -> [WorkspaceSummary] {
        summaries.enumerated().sorted { a, b in
            let la = a.element.lastAt ?? "", lb = b.element.lastAt ?? ""
            return la != lb ? la > lb : a.offset < b.offset
        }.map(\.element)
    }

    /// The chat the words "Needs your OK" are about (ORCH-6217): the newest one that waits. Before, they stood in front of
    /// the newest chat of all, and named a ticket that asked nothing. nil = the question is not in a ticket's chat.
    /// `read`: the tickets ("<workspace>|<ticket>") whose questions were all marked as read (ORCH-6352).
    static func waiting(_ summary: WorkspaceSummary, read: Set<String> = []) -> Preview? {
        summary.topics.filter { $0.status == .waitingOnYou && !read.contains(summary.id + "|" + ($0.id.ticket ?? "")) }.max { ($0.lastAt ?? "") < ($1.lastAt ?? "") }
            .map { Preview(title: $0.title, text: ChatsRowRules.preview($0.lastLine), working: false) }
    }

    /// The questions of a workspace that still ask: what Needs you lists of it, so Read all always takes the words off the
    /// row (ORCH-6352). A command card was never one of them.
    static func asking(_ left: NeedsYouRules.List) -> Int { left.holds.filter { $0.item.command == nil }.count }

    /// The newest chat of the workspace: its title, then its last line ("working…" while the helper is busy and
    /// nothing is unread). "No chats yet" when the workspace has no message at all.
    /// `away` (ORCH-6374): its computer is not reachable, so nobody knows that it works: the row says that instead, or the
    /// chat's last line when it says so already (`told`).
    static func preview(_ summary: WorkspaceSummary, away: Bool = false, told: Bool = false) -> Preview {
        let newest = summary.topics.filter { $0.lastAt != nil && $0.lastAt == summary.lastAt }.first
        if let topic = newest {
            let working = topic.status == .working && !topic.isStarting && topic.unread == 0
            let text = ChatsRowRules.preview(topic.lastLine, starting: topic.isStarting)
            if working, away { return Preview(title: topic.title, text: told ? text : TicketStepWords.notReachable, working: false) }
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
