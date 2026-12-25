import SwiftUI

/// A request to the person from the feed (message standard §4, §6.2, §12; ORCH-2834): the summary, the details, then
/// one button per option (the recommended one filled). After the answer the buttons go and the state shows where it was
/// answered: "Answered on the phone · from the relay" until the workspace checks it, "Answered in the browser",
/// "Answered in the workspace", "No longer needed".
struct RequestCardView: View {
    let card: RequestCard
    var onOpenArtifact: (String) -> Void = { _ in }
    /// Files and links of the card's ticket: a file named in the question opens, a pull request number finds its address.
    var attachments: [TicketSnapshot.Attachment] = []
    @Environment(AppModel.self) private var model

    private var pending: String? { model.v2Pending[card.id] }
    private var label: String? { V2Words.label(card) }
    private var words: String { card.title + "\n" + card.details }

    /// The option this phone chose (on its way, taken, or not sent); nil when it was answered elsewhere or not yet.
    private var chosen: RequestCard.Option? {
        guard let id = RequestAnswerRules.chosen(pending: pending, accepted: model.v2Accepted[card.id],
                                                 failed: model.v2Failed[card.id], isOpen: card.isOpen) else { return nil }
        return card.options.first { $0.id == id }
    }
    private var receipt: Receipt? {
        RequestAnswerRules.receipt(pending: pending != nil, accepted: model.v2Accepted[card.id] != nil,
                                  failed: card.isOpen && model.v2Failed[card.id] != nil, state: card.state)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(MarkdownBlocks.inline(card.title, attachments: attachments)).themeFont(17, .semibold).fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("request-title")
            if !card.details.isEmpty {
                MarkdownView(text: card.details, size: 15, attachments: attachments).foregroundStyle(Theme.text)
                    .accessibilityElement(children: .contain).accessibilityIdentifier("request-details")
            }
            if !MessageChips.find(words).isEmpty { MessageChipRow(text: words, workspace: card.owner, attachments: attachments) }
            if let chosen, let receipt {
                answerLine(chosen, receipt)
            }
            if let label {
                VStack(alignment: .leading, spacing: 2) {
                    Text(label).themeFont(15, .semibold).foregroundStyle(Theme.muted).accessibilityIdentifier("request-state")
                    if let reason = card.state?.reason, !reason.isEmpty, ["answered", "expired", "taken_back"].contains(card.state?.value ?? "") {
                        Text(verbatim: reason).themeFont(13).foregroundStyle(Theme.muted)
                    }
                }
            } else if card.isOpen && chosen == nil {
                buttons
            }
        }.padding(16).frame(maxWidth: .infinity, alignment: .leading)
            // ORCH-5778: an address, a shared page or a file named in a question opens from the card, as in a message
            .environment(\.openURL, OpenURLAction { url in
                guard let id = MessageLinks.viewerId(url) else { return .systemAction }
                onOpenArtifact(id)
                return .handled
            })
            .background(Theme.surface2, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous)
                .stroke(card.isOpen && chosen == nil ? Theme.warn.opacity(0.35) : Theme.border))
            .accessibilityElement(children: .contain).accessibilityIdentifier("request-\(card.id)")
    }

    /// ORCH-3999 (owner 11 Dec): the tapped answer at once, as the person's own line with ticks: a clock while it goes,
    /// one tick when the relay has it, two when the workspace has it; "Not sent" with Try again when it did not go.
    private func answerLine(_ option: RequestCard.Option, _ receipt: Receipt) -> some View {
        VStack(alignment: .trailing, spacing: 4) {
            Text(verbatim: option.text).themeFont(15, .semibold).foregroundStyle(Theme.text)
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(Theme.mineFill, in: RoundedRectangle(cornerRadius: Theme.Radius.l, style: .continuous))
            ReceiptView(receipt: receipt, time: "", onRetry: { Task { await model.answerRequest(card, option: option) } },
                        onDiscard: { model.setV2Answer(card.id, failed: .some(nil)) })
        }.frame(maxWidth: .infinity, alignment: .trailing)
            .accessibilityElement(children: .contain).accessibilityIdentifier("request-sent")
    }

    private var buttons: some View {
        let row = ForEach(card.options, id: \.id) { option in
            Button(option.text) { Task { await model.answerRequest(card, option: option) } }
                .buttonStyle(ChoiceButtonStyle(primary: option.recommended)).accessibilityIdentifier("request-option-\(option.id)")
        }
        return ChoiceRow { row }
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
