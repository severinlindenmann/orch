import SwiftUI

/// The first place of the bottom bar (ORCH-5922): every workspace's questions and results to check. A question is
/// answered on its card; an answered one slides out and the next one moves up.
struct NeedsYouView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.openURL) private var openURL
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0
    /// Its own stack: Back from a ticket returns here.
    @State private var path: [ChatRoute] = []
    @State private var viewing: ArtifactItem?
    @State private var toast: ArchiveToast?
    /// The ones marked as read are open under their line.
    @State private var readOpen = false

    var body: some View {
        let _ = aliasRevision
        let (list, read) = model.needsSplit
        NavigationStack(path: $path) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text(NeedsYouRules.title).themeFont(34, .bold).accessibilityAddTraits(.isHeader).padding(.top, 8)
                    ModelMessage()
                    TapProblemLine()
                    NotificationBanner()
                    if list.count == 0 {
                        if model.showsLoadingPlaceholder {   // nothing is known yet: with a message above there is nothing more to say
                            if model.message == nil { ProgressView().frame(maxWidth: .infinity).padding(.vertical, 40) }
                        } else {
                            Text(NeedsYouRules.empty).themeFont(17).foregroundStyle(Theme.muted)
                                .frame(maxWidth: .infinity).padding(.vertical, 40)
                                .accessibilityIdentifier("needs-empty")
                        }
                    }
                    if !list.holds.isEmpty {
                        Eyebrow(text: NeedsYouRules.holdsTitle)
                        ForEach(list.holds) { hold in
                            HoldCard(hold: hold, onOpen: { open(hold.conversation) }, onWriteOwn: { open(hold.conversation, reply: $0) },
                                     onOpenArtifact: { openArtifact($0, in: hold.conversation) }, onRead: { markRead(hold.conversation) }).transition(slide)
                        }
                    }
                    if !list.results.isEmpty {
                        Eyebrow(text: NeedsYouRules.resultsTitle).padding(.top, 8)
                        ForEach(list.results) { result in resultCard(result, canRead: true).transition(slide) }
                    }
                    readLine(read)
                }
                .padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 24)
                .animation(Motion.smooth(reduceMotion), value: list.ids + read.ids)
                .bannerMotion()
            }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.refresh() }
            .archiveToast($toast, bottom: 24)
            .chatDestinations($path, tab: .needs)
            .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
        }
    }

    /// The way back to what was marked as read (ORCH-6352): a quiet line at the end, the same cards behind a tap.
    @ViewBuilder private func readLine(_ read: NeedsYouRules.List) -> some View {
        if read.count > 0 {
            Button { withAnimation(Motion.smooth(reduceMotion)) { readOpen.toggle() } } label: {
                HStack(spacing: 12) {
                    Image(systemName: "checkmark.message").themeFont(17).frame(width: 24).accessibilityHidden(true)
                    Text(NeedsYouRules.readLine(read.count)).themeFont(15)
                    Spacer(minLength: 8)
                    Image(systemName: "chevron.down").themeFont(13, .semibold).rotationEffect(.degrees(readOpen ? 180 : 0)).accessibilityHidden(true)
                }.foregroundStyle(Theme.muted).frame(minHeight: 44).contentShape(Rectangle())
            }.buttonStyle(PressStyle()).accessibilityIdentifier("needs-read-line").accessibilityValue(readOpen ? "Open" : "Closed")
            if readOpen {
                Text(NeedsYouRules.readExplain).themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("needs-read-explain")
                ForEach(read.holds) { hold in
                    HoldCard(hold: hold, onOpen: { open(hold.conversation) }, onWriteOwn: { open(hold.conversation, reply: $0) },
                             onOpenArtifact: { openArtifact($0, in: hold.conversation) }).transition(.opacity)
                }
                ForEach(read.results) { result in resultCard(result, canRead: false).transition(.opacity) }
            }
        }
    }

    private func markRead(_ chat: ConversationID) {
        guard model.markAsRead(chat) else { return }
        let title = chat.ticket.flatMap { model.ticket(chat.workspace, $0)?.displayTitle } ?? name(chat.workspace)
        toast = ArchiveToast(text: NeedsYouRules.readDone(title), undo: { model.undoReadAll() }, kind: "read")
        model.showAnnouncement(NeedsYouRules.readDone(title))
    }

    private var slide: AnyTransition {
        reduceMotion ? .identity : .asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity),
                                               removal: .move(edge: .leading).combined(with: .opacity))
    }

    private func name(_ workspaceId: String) -> String {
        model.workspace(workspaceId).map { WorkspaceAlias.name(for: $0) } ?? "Workspace"
    }

    /// Opens the chat the card is in; `reply` puts "Write your own" straight into its message box.
    private func open(_ chat: ConversationID, reply: ReplyPreview? = nil) {
        if let reply { model.replyOnOpen = AppModel.ReplyOnOpen(chat: chat, preview: reply) }
        switch chat {
        case .general(let ws): path = [.general(ws)]
        case .topic(let ws, let t): path = [.ticket(workspace: ws, ticket: t)]
        case .starting(let ws, let id): path = [.starting(workspace: ws, id: id)]
        }
    }

    private func openArtifact(_ id: String, in chat: ConversationID) {
        guard let item = model.artifact(id, in: chat) else { return }
        if let url = item.webPage { openURL(url) } else if item.kind != ArtifactItem.Kind.link { viewing = item }
    }

    private func resultCard(_ result: NeedsYouRules.Result, canRead: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(NeedsYouRules.place("Result", workspace: name(result.workspace), key: result.key, time: ShellTime.short(result.at)))
                .themeFont(13).foregroundStyle(Theme.muted)
            Text(result.title).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
            Button(NeedsYouRules.openResult) { open(.topic(workspace: result.workspace, ticket: result.ticket)) }
                .buttonStyle(ChoiceButtonStyle(primary: true))
                .accessibilityIdentifier("needs-result-\(result.id)")
            if canRead { MarkReadButton(id: result.id) { markRead(result.conversation) } }
        }
        .cardFrame(waits: false)
        .accessibilityElement(children: .contain)
    }
}

/// The quiet way off the list: the whole ticket is read, nothing is answered (ORCH-6352).
private struct MarkReadButton: View {
    let id: String
    let read: () -> Void
    var body: some View {
        Button(action: read) {
            Label(NeedsYouRules.markRead, systemImage: "checkmark.message").themeFont(15).foregroundStyle(Theme.muted)
                .frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(PressStyle()).accessibilityIdentifier("needs-read-\(id)")
    }
}

/// One card that holds up work: "Question · Pilatus · PIL-44" with the ticket's title under it (a tap opens the chat),
/// then the chat's own card without its frame. On Needs you and in the Needs you part of a Space.
struct HoldCard: View {
    let hold: NeedsYouRules.Hold
    /// Inside its Space: the heading names neither the workspace nor the Space again.
    var inSpace = false
    let onOpen: () -> Void
    let onWriteOwn: (ReplyPreview) -> Void
    let onOpenArtifact: (String) -> Void
    /// "Mark as read" under the card; nil in a Space and among the ones that are read already.
    var onRead: (() -> Void)? = nil
    @Environment(AppModel.self) private var model
    @AppStorage("workspaceAliasRevision") private var aliasRevision = 0

    private var chat: ConversationID { hold.conversation }
    private var ticket: Ticket? { chat.ticket.flatMap { model.ticket(chat.workspace, $0) } }
    private var name: String { model.workspace(chat.workspace).map { WorkspaceAlias.name(for: $0) } ?? "Workspace" }
    private var kind: String {
        hold.item.command != nil || hold.item.question?.isAllow == true ? "Permission" : "Question"
    }

    var body: some View {
        let _ = aliasRevision
        VStack(alignment: .leading, spacing: 8) {
            heading
            content.environment(\.insideCard, true)
            if let onRead { MarkReadButton(id: hold.id, read: onRead) }
        }.cardFrame(waits: true).accessibilityElement(children: .contain)
    }

    private var heading: some View {
        let key = hold.item.ticketKey ?? ticket?.key
        let line = NeedsYouRules.place(kind, workspace: inSpace ? "" : name, key: inSpace ? key : hold.space?.name ?? key)
        return Button(action: onOpen) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(line).themeFont(13, .semibold).foregroundStyle(Theme.warn)
                    Spacer(minLength: 0)
                    ShellChevron()
                }
                if let ticket { Text(ticket.displayTitle).themeFont(17, .semibold).foregroundStyle(Theme.text) }
            }.multilineTextAlignment(.leading).frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
        }
        .buttonStyle(PressStyle())
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("needs-open-\(hold.id)")
    }

    @ViewBuilder private var content: some View {
        if let command = hold.item.command {
            CommandCardView(card: command, here: command.target == chat.workspace)
        } else if let request = hold.item.request {
            RequestCardView(card: request, onWriteOwn: { r in
                onWriteOwn(ReplyPreview(messageId: r.id, title: "Answer:", quote: r.title, request: r))
            }, onOpenArtifact: onOpenArtifact, attachments: ticket?.view?.attachments ?? [])
        } else if hold.item.question != nil {
            QuestionCard(item: hold.item, conversationId: chat, onReply: { q in
                onWriteOwn(ReplyPreview(messageId: q.id, title: "Answering \(name)", quote: q.message.body.text,
                                        answering: inSpace ? q : nil))   // in a Space the message box writes to its lead, not to this ticket
            }, onWriteOwn: { q in
                onWriteOwn(ReplyPreview(messageId: q.id, title: "Answer:", quote: q.message.body.text, answering: q))
            }, onOpenArtifact: onOpenArtifact)
        }
    }
}
