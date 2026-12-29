import SwiftUI

struct WorkspaceView: View {
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    let workspaceId: String
    @Environment(AppModel.self) private var model
    @State private var newTopic = false
    @State private var deleting: ConversationID?
    @State private var toast: ArchiveToast?
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    private var summary: WorkspaceSummary? { model.allWorkspaceSummaries.first { $0.id == workspaceId } }
    private var name: String { summary.map { WorkspaceAlias.name(for: $0.workspace) } ?? "Workspace" }

    static let activeOrder: [TopicStatus] = [.waitingOnYou, .review, .working, .waiting, .paused, .backlog]

    /// The line under General chat: its last message; nothing yet invites a first one. (A helper at work on a ticket
    /// says so on that ticket's row, not here.)
    static func helperLine(name: String, lastLine: String) -> String {
        let line = lastLine.trimmingCharacters(in: .whitespacesAndNewlines)
        return line.isEmpty ? "Talk to \(name)" : line
    }

    var body: some View {
        let _ = aliasRevision
        let parts = summary.map { model.split($0) }
        let topics = WorkspaceChatsRules.ordered(parts?.topics ?? [])
        let groups = GroupRoomRules.rows(model.groups).filter { $0.key.host == workspaceId }
        List {
            Group {
                ModelMessage()
                AcceptWorkspaceCard(workspaceId: workspaceId)
                MobileModeBanner(workspaceId: workspaceId)
                ToolAlertBanner(workspaceId: workspaceId)
            }.listRowBackground(Color.clear).listRowSeparator(.hidden).listRowInsets(EdgeInsets(top: 9, leading: 16, bottom: 9, trailing: 16))
            // The dashboard and pinned pages stand above the chats, never between two of them (ORCH-6216, owner 27 Dec)
            if let pinned = StartRules.shown(StartRules.rows(model.workspaces.filter { $0.id == workspaceId })).first {
                PinnedPages(row: pinned)
                    .listRowBackground(Color.clear).listRowSeparator(.hidden)
                    .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
            }
            // General chat is always there and the first chat (ORCH-6216)
            generalRow.listRowBackground(Theme.bg).listRowSeparator(.hidden, edges: .top).listRowSeparatorTint(Theme.border)
                .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 10, trailing: 16))
            let spaces = summary?.workspace.spaces ?? []
            if !spaces.isEmpty { SpacesBlock(workspaceId: workspaceId, spaces: spaces) }
            Section {
                if !spaces.isEmpty { SpacesBlock.heading("Chats") }
                ForEach(SpaceQuestionRules.rows(model.questions, answers: model.answers, workspace: workspaceId)
                    .filter { row in !spaces.contains { $0.id == row.space.id } }) {
                    SpaceQuestionsRow(workspaceId: workspaceId, row: $0)
                }
                ForEach(topics) { topic in topicRow(topic) }
                ForEach(WorkspaceChatsRules.questionsWithoutRow(model.questions, answers: model.answers, workspace: workspaceId,
                                                                rows: Set((summary?.topics ?? []).compactMap { $0.id.ticket }))) { q in questionRow(q) }
                ForEach(groups, id: \.key) { GroupListRow(group: $0) }
                if summary != nil && topics.isEmpty && groups.isEmpty && (summary?.general.lastLine ?? "").isEmpty {
                    Text("No chats yet. Tap + to start one.").themeFont(15).foregroundStyle(Theme.muted)
                        .accessibilityIdentifier("workspace-empty")
                }
            }.listRowBackground(Theme.bg).listRowSeparatorTint(Theme.border)
                .listRowInsets(EdgeInsets(top: 10, leading: 16, bottom: 10, trailing: 16))
            let finished = GroupRoomRules.rows(model.groups, closed: true).filter { $0.key.host == workspaceId }.count
            if finished > 0 {
                Section {
                    NavigationLink(value: ChatRoute.groupHistory) {
                        HStack(spacing: 12) {
                            Image(systemName: "checkmark.circle").themeFont(20).dynamicTypeSize(...DynamicTypeSize.xxxLarge).foregroundStyle(Theme.muted).frame(width: 24).accessibilityHidden(true)
                            Text("Finished groups").themeFont(17, .semibold)
                            Spacer()
                            Text("\(finished)").themeFont(15).foregroundStyle(Theme.muted)
                        }.frame(minHeight: 44)
                    }.foregroundStyle(Theme.text).accessibilityIdentifier("group-history").navigationLinkIndicatorVisibility(.hidden)
                        .listRowInsets(EdgeInsets(top: 12, leading: 16, bottom: 12, trailing: 16))
                        .listRowBackground(Theme.bg).listRowSeparator(.hidden)
                }
            }
            if let count = parts?.archived.count, count > 0 {
                Section {
                    NavigationLink { ArchivedView(workspaceId: workspaceId) } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "archivebox").themeFont(20).foregroundStyle(Theme.muted)
                                .frame(width: 24).accessibilityHidden(true)
                            Text("Archived").themeFont(17, .semibold)
                            Spacer()
                            Text("\(count)").themeFont(15).foregroundStyle(Theme.muted)
                        }.frame(minHeight: 44)
                    }.foregroundStyle(Theme.text).accessibilityIdentifier("archived-row").navigationLinkIndicatorVisibility(.hidden)
                        .accessibilityLabel("Archived").accessibilityValue("\(count) chat\(count == 1 ? "" : "s")")
                        .listRowInsets(EdgeInsets(top: 12, leading: 16, bottom: 12, trailing: 16))
                        .listRowBackground(Theme.bg).listRowSeparator(.hidden)
                }
            }
        }.listStyle(.plain).scrollContentBackground(.hidden)
        .bannerMotion(workspaceId: workspaceId)
        .background(Theme.bg.ignoresSafeArea())
        .navigationTitle(name).navigationBarTitleDisplayMode(.inline)   // a large one is never drawn under our own bar on iOS 26 (ORCH-6289)
        .toolbar(.visible, for: .navigationBar)
        .toolbar {
            // Mute and info of the workspace stay one tap away (every feature stays, FEATURES.md); the mockup's + sits last.
            // ORCH-3434 pick A (8 Dec): one tight group of three, 44 pt apart (one item, so the bar adds no gaps between them).
            ToolbarItem(placement: .topBarTrailing) {
                HStack(spacing: HeaderGroup.spacing) {
                    TimelineView(.everyMinute) { context in
                        HeaderMuteButton(name: name, muted: summary?.workspace.isMuted(now: context.date) ?? false) { mute in
                            Task { await model.setMute(workspaceId, mute) }
                        }
                    }
                    NavigationLink(value: ChatRoute.info(workspace: workspaceId, ticket: nil)) {
                        Image(systemName: "info.circle").themeFont(20).frame(width: 44, height: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityLabel("Chat info").accessibilityIdentifier("workspace-info")
                    Button { newTopic = true } label: {
                        Image(systemName: "plus").themeFont(20).frame(width: 44, height: 44).contentShape(Rectangle())
                    }.buttonStyle(PressStyle()).foregroundStyle(Theme.text)
                        .accessibilityLabel("New ticket in \(name)").accessibilityIdentifier("workspace-new-chat")
                }.accessibilityElement(children: .contain).accessibilityIdentifier("workspace-actions")
            }
        }
        .sheet(isPresented: $newTopic) {
            NewTopicScreen(workspaceId: workspaceId, asSheet: true).presentationDetents([.large])
        }
        .refreshable { await model.refresh() }
        .confirmDelete($deleting) { id in withAnimation(Motion.smooth(reduceMotion)) { model.deleteChat(id) } }
        .archiveToast($toast, bottom: 24)
    }

    private func archive(_ id: ConversationID) {
        withAnimation(Motion.smooth(reduceMotion)) { model.archiveChat(id) }
        toast = ArchiveToast(text: "Chat archived") { withAnimation(Motion.smooth(reduceMotion)) { model.moveBack(id) } }
    }
    private func markRead(_ topic: TopicSummary) {
        guard model.markAsRead(topic.id) else { return }
        toast = ArchiveToast(text: NeedsYouRules.readDone(topic.title), undo: { model.undoReadAll() }, kind: "read")
        model.showAnnouncement(NeedsYouRules.readDone(topic.title))
    }
    @ViewBuilder private func chatMenu(_ id: ConversationID, status: TopicStatus) -> some View {
        // A long swipe only shows the two buttons: it never archives or deletes on its own.
        Button { archive(id) } label: { Label("Archive", systemImage: "archivebox") }.tint(Theme.brand)
        if ArchiveStore.canDelete(status) {
            Button(role: .destructive) { deleting = id } label: { Label("Delete", systemImage: "trash") }.tint(Theme.danger)
        }
    }

    private var generalRow: some View {
        NavigationLink { ChatRoomView(workspaceId: workspaceId).toolbar(.visible, for: .navigationBar) } label: {
            ChatRowLabel(badgeName: name, icon: summary?.workspace.icon, color: summary?.workspace.color, title: ConversationRules.generalName,
                         status: nil, preview: Self.helperLine(name: name, lastLine: summary?.general.lastLine ?? ""),
                         at: summary?.general.lastAt, unread: summary?.general.unread ?? 0)
        }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).accessibilityIdentifier("general-\(workspaceId)").navigationLinkIndicatorVisibility(.hidden)
    }

    /// An open question on a ticket this phone has no chat row for yet: its own row, so it can always be answered.
    @ViewBuilder private func questionRow(_ q: Question) -> some View {
        if let ticket = q.message.ticket {
            let title = (q.message.body.title ?? "").isEmpty ? "Question" : (q.message.body.title ?? "")
            NavigationLink(value: ChatRoute.ticket(workspace: workspaceId, ticket: ticket)) {
                ChatRowLabel(badgeName: title, title: title,
                             status: WorkspaceChatsRules.Status(key: nil, words: TopicStatus.waitingOnYou.chip, tone: .needsYou),
                             preview: q.message.body.text, at: q.message.createdAt, unread: 0)
            }.buttonStyle(PressStyle()).foregroundStyle(Theme.text).navigationLinkIndicatorVisibility(.hidden)
                .accessibilityIdentifier("ticket-\(workspaceId)|\(ticket)")
        }
    }

    private func topicLabel(_ topic: TopicSummary, away: Bool) -> some View {
        ChatRowLabel(badgeName: topic.title, title: topic.title, status: WorkspaceChatsRules.status(topic, away: away),
                     preview: topic.isStarting ? "" : ChatsRowRules.preview(topic.lastLine),   // "Getting started…" is the status line above, said once
                     at: topic.lastAt, unread: topic.unread)
    }

    @ViewBuilder private func topicRow(_ topic: TopicSummary) -> some View {
        let label = Group {
            // only a working one says that its computer is not reachable, as in Tickets (ORCH-6362)
            if topic.status == .working, !topic.isStarting {
                WhenAway(workspace: workspaceId) { _ in topicLabel(topic, away: true) } here: { topicLabel(topic, away: false) }
            } else { topicLabel(topic, away: false) }
        }
        if let ticket = topic.id.ticket, !topic.isStarting {
            NavigationLink(value: ChatRoute.ticket(workspace: workspaceId, ticket: ticket)) { label }
                .buttonStyle(PressStyle()).foregroundStyle(Theme.text).navigationLinkIndicatorVisibility(.hidden)
                .accessibilityIdentifier("ticket-\(workspaceId)|\(ticket)")
                .swipeActions(edge: .trailing, allowsFullSwipe: false) { chatMenu(topic.id, status: topic.status) }
                .contextMenu {
                    MarkReadItem(chat: topic.id) { markRead(topic) }
                    chatMenu(topic.id, status: topic.status)
                }
        } else {
            label.accessibilityElement(children: .combine).accessibilityIdentifier("ticket-" + ReadState.key(topic.id))
        }
    }
}

/// The chats of one workspace (draft A screen 04): newest first; a line "FERN-20 · Helper is working" under the title.
enum WorkspaceChatsRules {
    struct Status: Equatable { let key: String?; let words: String; let tone: Tone }
    enum Tone: Equatable { case muted, working, needsYou }

    static func ordered(_ topics: [TopicSummary]) -> [TopicSummary] {
        topics.enumerated().sorted { a, b in
            let la = a.element.lastAt ?? "", lb = b.element.lastAt ?? ""
            return la != lb ? la > lb : a.offset < b.offset
        }.map(\.element)
    }

    /// The Workspaces list has no "Needs your OK" section (draft A). A question on a ticket without a chat row here
    /// (no ticket update reached the phone) gets a row of its own: the oldest open question per ticket. A question of a
    /// Space is in its Space's one row instead (ORCH-4413, `SpaceQuestionRules`).
    static func questionsWithoutRow(_ questions: [Question], answers: [String: String], workspace: String, rows: Set<String>) -> [Question] {
        ChatsRowRules.needsYou(questions.filter { $0.message.body.groupRef == nil && $0.message.body.space == nil }, answers: answers).filter { q in
            guard q.message.from == workspace, let ticket = q.message.ticket else { return false }
            return !rows.contains(ticket)
        }
    }

    static func status(_ topic: TopicSummary, away: Bool = false) -> Status {
        if topic.isStarting { return Status(key: nil, words: "Getting started…", tone: .muted) }
        switch topic.status {
        case .working where away: return Status(key: topic.key, words: TicketStepWords.notReachable, tone: .needsYou)
        case .working: return Status(key: topic.key, words: "Helper is working", tone: .working)
        case .waitingOnYou: return Status(key: topic.key, words: topic.status.chip, tone: .needsYou)   // owner words: "Needs your OK"
        default: return Status(key: topic.key, words: topic.status.chip, tone: .muted)
        }
    }
}

/// One chat row (workspace screen): round badge, title and time, a status line, the last line and the unread count.
struct ChatRowLabel: View {
    let badgeName: String
    var icon: String? = nil
    var color: String? = nil
    let title: String
    let status: WorkspaceChatsRules.Status?
    let preview: String
    let at: String?
    let unread: Int
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            WorkspaceBadge(name: badgeName, icon: icon, color: color, size: 52)
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(title).themeFont(17, .semibold).lineLimit(ChatsRowRules.titleLines(typeSize.isAccessibilitySize))
                    Spacer(minLength: 4)
                    Text(ShellTime.short(at)).themeFont(13).foregroundStyle(unread > 0 ? Theme.brand : Theme.muted)
                        .lineLimit(1).minimumScaleFactor(0.8)
                }
                if let status {
                    HStack(spacing: 6) {
                        if let key = status.key, !key.isEmpty {
                            Text(key).themeFont(14).foregroundStyle(Theme.muted)
                            Text("·").themeFont(14).foregroundStyle(Theme.muted).accessibilityHidden(true)
                        }
                        Text(status.words).themeFont(14).foregroundStyle(tone(status.tone))
                    }.lineLimit(1)
                }
                if !preview.isEmpty || unread > 0 {
                    HStack(alignment: .top, spacing: 8) {
                        Text(preview).themeFont(15).foregroundStyle(Theme.muted)
                            .lineLimit(ChatsRowRules.detailLines(typeSize.isAccessibilitySize))
                            .frame(maxWidth: .infinity, alignment: .leading)
                        ShellBadge(count: unread)
                    }
                }
            }.frame(maxWidth: .infinity, alignment: .leading).multilineTextAlignment(.leading)
        }.contentShape(Rectangle())
    }

    private func tone(_ t: WorkspaceChatsRules.Tone) -> Color {
        switch t { case .muted: Theme.muted; case .working: Theme.brand; case .needsYou: Theme.warn }
    }
}
