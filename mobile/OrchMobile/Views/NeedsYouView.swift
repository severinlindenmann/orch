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

    var body: some View {
        let _ = aliasRevision
        let list = model.needsYou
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
                                     onOpenArtifact: { openArtifact($0, in: hold.conversation) }).transition(slide)
                        }
                    }
                    if !list.results.isEmpty {
                        Eyebrow(text: NeedsYouRules.resultsTitle).padding(.top, 8)
                        ForEach(list.results) { result in resultCard(result).transition(slide) }
                    }
                }
                .padding(.horizontal, 16).padding(.top, 16).padding(.bottom, 24)
                .animation(Motion.smooth(reduceMotion), value: list.ids)
                .bannerMotion()
            }
            .background(Theme.bg.ignoresSafeArea())
            .toolbar(.hidden, for: .navigationBar)
            .refreshable { await model.refresh() }
            .chatDestinations($path, tab: .needs)
            .fullScreenCover(item: $viewing) { ArtifactViewer(item: $0) }
        }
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

    private func resultCard(_ result: NeedsYouRules.Result) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(NeedsYouRules.place("Result", workspace: name(result.workspace), key: result.key, time: ShellTime.short(result.at)))
                .themeFont(13).foregroundStyle(Theme.muted)
            Text(result.title).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
            Button(NeedsYouRules.openResult) { open(.topic(workspace: result.workspace, ticket: result.ticket)) }
                .buttonStyle(ChoiceButtonStyle(primary: true))
                .accessibilityIdentifier("needs-result-\(result.id)")
        }
        .cardFrame(waits: false)
        .accessibilityElement(children: .contain)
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
