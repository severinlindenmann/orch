import SwiftUI

/// A request to the person from the feed (message standard §4, §6.2, §12; ORCH-2834): the summary, the details, then
/// one button per option (the recommended one filled). After the answer the buttons go and the state shows where it was
/// answered: "Answered on the phone · sent" until the workspace checks it, "Answered in the browser",
/// "Answered in the workspace", "No longer needed".
struct RequestCardView: View {
    @Environment(\.underDayHeading) private var underDayHeading
    let card: RequestCard
    var onWriteOwn: (RequestCard) -> Void = { _ in }
    var onOpenArtifact: (String) -> Void = { _ in }
    /// "Needs your OK · 1 of 2" among the chat's open questions; nil = not one of them (a review round, answered).
    var position: (n: Int, of: Int)? = nil
    /// Files and links of the card's ticket: a file named in the question opens, a pull request number finds its address.
    var attachments: [TicketSnapshot.Attachment] = []
    @Environment(AppModel.self) private var model
    @Environment(\.insideCard) private var insideCard

    /// The ticket's chat shows this phone's answer as a line of its own (ReviewRules.trace): the card does not repeat it.
    private var told: Bool { !insideCard && ReviewRules.trace(card, own: model.ownReviews[card.id]) != nil }
    /// An answer with files waits in the outbox, also after a restart (ORCH-6312).
    private var kept: OutboxItem? { card.isOpen ? model.keptAnswer(to: card.id) : nil }
    private var pending: String? { model.v2Pending[card.id] ?? (kept?.isWaiting == true ? RequestCard.Option.ownId : nil) }
    private var failed: String? { model.v2Failed[card.id] ?? (kept?.failure != nil ? RequestCard.Option.ownId : nil) }
    private var label: String? { V2Words.label(card) }
    private var words: String { card.title + "\n" + card.details }
    private var request: WorkspaceRequestCard? { card.workspaceRequest }

    /// The option this phone chose (on its way, taken, or not sent); nil when it was answered elsewhere or not yet.
    private var chosen: RequestCard.Option? {
        guard let id = RequestAnswerRules.chosen(pending: pending, accepted: model.v2Accepted[card.id],
                                                 failed: failed, isOpen: card.isOpen) else { return nil }
        return model.requestOption(card, id: id)
    }
    private var receipt: Receipt? {
        RequestAnswerRules.receipt(pending: pending != nil, accepted: model.v2Accepted[card.id] != nil,
                                  failed: card.isOpen && failed != nil, state: card.state)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let position, model.v2Chosen[card.id] == nil, chosen == nil {
                Text(ConversationRules.needsYouText(position: position.n, of: position.of)).themeFont(13, .semibold)
                    .foregroundStyle(Theme.warn).accessibilityIdentifier("request-needs-ok")
            }
            // the title names another workspace: its name is plain text, never a link
            (request.map { Text(verbatim: $0.title) } ?? Text(MarkdownBlocks.inline(card.title, attachments: attachments))).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("request-title")
            if let theirs = request?.theirWords, !theirs.isEmpty {
                Text(verbatim: theirs).themeFont(15).fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("request-said")
            }
            if !card.details.isEmpty, request?.isAnswer != false {
                MarkdownView(text: card.details, size: 15, attachments: attachments).foregroundStyle(Theme.text)
                    .accessibilityElement(children: .contain).accessibilityIdentifier("request-details")
            }
            // ORCH-6262: another workspace's words stay text, their links too
            if request?.isAnswer != false, !MessageChips.find(words).isEmpty { MessageChipRow(text: words, workspace: card.owner, attachments: attachments) }
            if !told, let chosen, let receipt {
                answerLine(chosen, receipt)
            }
            if told {
                EmptyView()
            } else if let label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).themeFont(15, .semibold).foregroundStyle(Theme.muted).accessibilityIdentifier("request-state")
                    if let reason = card.state?.reason, !reason.isEmpty, ["answered", "expired", "taken_back"].contains(card.state?.value ?? "") {
                        Text(verbatim: reason).themeFont(13).foregroundStyle(Theme.muted)
                    }
                }
            } else if let waiting = model.v2Chosen[card.id], card.isOpen {
                undoWindow(waiting)
            } else if card.isOpen && chosen == nil {
                if let line = SuggestionRules.line(card) { SuggestionLine(line: line) }
                buttons
                CardFootRow { ownWaysOut } end: { Text(ChatBuilder.bubbleTime(card.message.createdAt, underDayHeading: underDayHeading)).themeFont(13).foregroundStyle(Theme.muted) }
            }
        }
            // ORCH-5778: an address, a shared page or a file named in a question opens from the card, as in a message
            .environment(\.openURL, OpenURLAction { url in
                guard let id = MessageLinks.viewerId(url) else { return InAppLink.follow(url) }
                onOpenArtifact(id)
                return .handled
            })
            .cardFrame(waits: card.isOpen && chosen == nil)
            .accessibilityElement(children: .contain).accessibilityIdentifier("request-\(card.id)")
    }

    /// ORCH-3999 (owner 11 Dec): the tapped answer at once, as the person's own line with ticks: a clock while it goes,
    /// one tick when the relay has it, two when the workspace has it; "Not sent" with Try again when it did not go.
    private func answerLine(_ option: RequestCard.Option, _ receipt: Receipt) -> some View {
        VStack(alignment: .trailing, spacing: 4) {
            Text(verbatim: option.text).themeFont(15, .semibold).foregroundStyle(Theme.text)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(Theme.mineFill, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            ReceiptView(receipt: receipt, time: "", onRetry: { Task { if let kept { await model.retryAnswer(kept.clientId) } else { await model.answerRequest(card, option: option) } } },
                        onDiscard: { if let kept { model.discardAnswer(kept.clientId) } else { model.setV2Answer(card.id, failed: .some(nil)) } })
        }.frame(maxWidth: .infinity, alignment: .trailing)
            .accessibilityElement(children: .contain).accessibilityIdentifier("request-sent")
    }

    /// The tapped answer for 2 s with Undo, as on the older card (ORCH-5780).
    private func undoWindow(_ waiting: AppModel.ChosenRequest) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) { Image(systemName: "checkmark"); Text(verbatim: waiting.option.text) }
                .themeFont(15).padding(.horizontal, 12).padding(.vertical, 10).frame(minHeight: 44)
                .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
                .accessibilityElement(children: .ignore).accessibilityLabel(waiting.option.text).accessibilityValue("Selected")
                .accessibilityIdentifier("request-chosen")
            UndoCountdown(answer: waiting.option.text, seconds: waiting.hold ?? model.undoSeconds, start: waiting.at,
                          undoId: "undo-\(card.id)") { model.undoRequest(card.id) }
        }
    }

    private func optionButton(_ option: RequestCard.Option, title: String? = nil) -> some View {
        Button(title ?? option.text) {
            // Ask for changes asks for the words first, in the message box (ORCH-5666)
            if option.id == card.changesOption?.id { onWriteOwn(card) } else { model.chooseRequest(card, option: option) }
        }
            .buttonStyle(ChoiceButtonStyle(primary: option.recommended)).accessibilityIdentifier("request-option-\(option.id)")
    }

    @ViewBuilder private var buttons: some View {
        if let request {
            WorkspaceRequestTiles(options: card.options.map { ($0.id, $0.text) }, card: request) { id in
                if let option = card.options.first(where: { $0.id == id }) { model.chooseRequest(card, option: option) }
            }
        } else if card.options.contains(where: { card.previewId(for: $0) != nil }) {
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 8, alignment: .topLeading), GridItem(.flexible(), alignment: .topLeading)], alignment: .leading, spacing: 12) {
                ForEach(card.options, id: \.id) { option in
                    VStack(alignment: .leading, spacing: 8) {
                        let name = QuestionCardRules.previewHeading(option.text)
                        Text(verbatim: name).themeFont(17, .semibold)
                        if let id = card.previewId(for: option) {
                            OptionPreview(artifact: attachment(id), id: id, suggested: option.recommended, onOpen: onOpenArtifact)
                        }
                        optionButton(option, title: "Choose " + name)
                    }
                }
            }
        } else {
            ChoiceRow { ForEach(card.options, id: \.id) { option in optionButton(option) } }
        }
    }

    /// "Write your own" and "Discard", with the older card's words, only where the workspace takes them.
    @ViewBuilder private var ownWaysOut: some View {
        if card.showsWriteOwn, request?.isAnswer != false {
            Button { onWriteOwn(card) } label: {
                Text(request == nil ? "Write your own" : "Change").themeFont(15).foregroundStyle(Theme.brand).frame(minHeight: 44).contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityIdentifier("request-write-own")
        }
        if card.showsDiscard, request == nil {
            Button { model.chooseRequest(card, option: .discard) } label: {
                Text("Discard").themeFont(15).foregroundStyle(Theme.muted).frame(minHeight: 44).contentShape(Rectangle())
            }.buttonStyle(.plain).accessibilityIdentifier("request-discard")
                .accessibilityHint("Closes this question without an answer. The helper is told.")
        }
    }

    private func attachment(_ id: String) -> TicketSnapshot.Attachment? {
        guard let ticket = card.message.ticketId else { return nil }
        return model.ticket(card.owner, ticket)?.view?.attachments.first { $0.id == id }
    }
}

/// ORCH-3999: the ticks under the answer a person tapped on a request card.
enum RequestAnswerRules {
    /// The option this phone chose: on its way, taken by the relay (kept after the fold settles the card and clears the
    /// pending one), or not sent while the card is still open.
    static func chosen(pending: String?, accepted: String?, failed: String?, isOpen: Bool) -> String? {
        pending ?? accepted ?? (isOpen ? failed : nil)
    }

    static func receipt(pending: Bool, accepted: Bool, failed: Bool, state: V2ItemState?) -> Receipt? {
        if failed { return .failed(NotSentNote.generic) }
        if let s = state, s.value != "open", s.value != "read" {
            if ["expired", "taken_back"].contains(s.value) { return nil }   // the card's own label says it
            // a tie: the workspace names another answer that counts, so this phone's own is not shown as if it did (ORCH-5371)
            if s.value == "answered", !s.fromRelay, s.reason?.isEmpty == false { return nil }
            return s.fromRelay ? .sent : .delivered                         // the workspace said its word: two ticks
        }
        if accepted { return .sent }                                         // the relay took it
        return pending ? .queued : nil
    }
}
