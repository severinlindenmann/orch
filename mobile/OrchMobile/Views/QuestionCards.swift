import SwiftUI

struct QuestionCard: View, Equatable {
    @Environment(\.underDayHeading) private var underDayHeading
    let item: ConvItem
    let conversationId: ConversationID
    var onReply: (Question) -> Void
    var onWriteOwn: (Question) -> Void = { _ in }
    var onOpenArtifact: (String) -> Void
    var isStale: Bool = false
    var position: (n: Int, of: Int)? = nil
    @Environment(AppModel.self) private var model
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// Inside a Needs you card, which already names the kind, the workspace and the ticket.
    @Environment(\.insideCard) private var insideCard
    @Environment(\.ticketNamedAbove) private var ticketNamedAbove
    @State private var showOther = false
    /// The closures do the same for the same question, so they are left out (ORCH-4238). What the card reads from the
    /// model (pending answer, ticks, undo) redraws it by itself.
    nonisolated static func == (a: QuestionCard, b: QuestionCard) -> Bool {
        a.item == b.item && a.conversationId == b.conversationId && a.isStale == b.isStale
            && a.position?.n == b.position?.n && a.position?.of == b.position?.of
    }

    var body: some View {
        if let q = item.question {
            // Owner pick A (8 Dec): the card reads Answered on the tap; Undo for 2 s (ORCH-4230 q1), then Sending… -> Sent -> Accepted.
            // A refused answer reopens the card with "Not sent · Try again".
            let status = model.answerStatus(q)
            let refused: String? = { if case .failed(let id)? = status { id } else { nil } }()
            let chosen = item.answer ?? QuestionCardRules.shownAnswer(pending: model.pendingAnswers[q.id], queued: model.queuedAnswers[q.id],
                                                                      refused: refused != nil)
            VStack(alignment: .leading, spacing: 12) {
                if chosen != nil {
                    HStack(spacing: 4) {
                        Text("Answered")
                        if let at = model.answerTime(for: q.id) ?? model.pendingAnswerAt[q.id] { Text(ShellTime.clock(at)) }
                    }.themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("question-answered-\(q.id)")
                } else if !insideCard {
                    HStack(spacing: 6) {
                        if q.isAllow {
                            Image(systemName: "lock").accessibilityLabel("Permission")
                        }
                        Text(position.map { ConversationRules.needsYouText(position: $0.n, of: $0.of) } ?? "Needs your OK")
                    }.themeFont(13, .semibold).foregroundStyle(isStale ? Theme.muted : Theme.warn)
                }
                if let context = QuestionCardRules.context(q), !(insideCard || ticketNamedAbove) || context != cardTicket(q)?.displayTitle {
                    Text(context).themeFont(13).foregroundStyle(Theme.muted).lineLimit(3)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("question-context")
                }
                questionText(q)
                if isStale {
                    Text("This question is no longer open.").themeFont(13).foregroundStyle(Theme.muted)
                } else if let answer = item.answer {
                    answered(q, answer: answer)
                    if let status, status == .sent || status == .accepted { AnswerStatusLine(status: status) }
                } else if let answer = model.pendingAnswers[q.id], !model.sendingAnswers.contains(q.id) {
                    selectedChip(q, answer: answer)
                    UndoCountdown(answer: label(q, answer), seconds: model.undoSeconds, start: model.pendingAnswerAt[q.id] ?? Date(),
                                  undoId: "undo-\(q.id)") { model.undoAnswer(q) }.id(answer)
                } else if let answer = chosen {
                    selectedChip(q, answer: answer)
                    sendingLine(status ?? .sending)
                } else {
                    if let line = SuggestionRules.line(q) { SuggestionLine(line: line) }
                    options(q)
                    if let refused { notSentLine(refused) }
                }
                if isStale && chosen == nil && !insideCard {   // an open card has the time in its last row
                    timeText.frame(maxWidth: .infinity, alignment: .trailing)
                }
            }.foregroundStyle(isStale ? Theme.muted : Theme.text)
                .cardFrame(waits: chosen == nil && !isStale)
                .buttonStyle(PressStyle()).accessibilityElement(children: .contain)
                .accessibilityIdentifier("question-\(q.id)")
        }
    }

    private func questionText(_ q: Question) -> some View {
        // ORCH-6261: a request card says their words; what the choices do stands on the tiles
        let request = q.message.body.requestCard
        let text = request.map { card in
            card.isAnswer ? q.message.body.text : [card.title, card.theirWords].filter { !$0.isEmpty }.joined(separator: "\n\n")
        } ?? q.message.body.text
        let attachments = cardTicket(q)?.view?.attachments ?? []
        // ORCH-6262: another workspace's words stay text, their links too
        let attributed = request?.isAnswer == false ? AttributedString(text) : ArtifactMentions.attributed(text, attachments: attachments)
        return Text(attributed).themeFont(17).fixedSize(horizontal: false, vertical: true)
            .accessibilityIdentifier("question-artifact-link")
            .environment(\.openURL, OpenURLAction { url in
                guard let id = ArtifactMentions.attachmentId(from: url) else { return InAppLink.follow(url) }
                onOpenArtifact(id)
                return .handled
            })
    }

    private func label(_ q: Question, _ option: String) -> String { QuestionCardRules.label(q, option) }
    /// The card's ticket through the model's index (one lookup, not a scan of every ticket per draw; ORCH-3434).
    private func cardTicket(_ q: Question) -> Ticket? {
        (q.message.ticket ?? conversationId.ticket).flatMap { model.ticket(q.message.from, $0) }
    }

    @ViewBuilder private func options(_ q: Question) -> some View {
        let previews = q.message.body.options.filter { q.previewId(for: $0) != nil }
        if q.message.body.options.isEmpty {
            Button { onReply(q) } label: {
                Label("Reply", systemImage: "arrow.turn.up.left").themeFont(15, .medium)
                    .padding(.horizontal, 16).frame(minHeight: 44)
                    .foregroundStyle(Theme.brand).background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            }.accessibilityIdentifier("question-reply").disabled(model.pendingAnswers[q.id] != nil)
        } else if let card = q.message.body.requestCard {
            WorkspaceRequestTiles(options: q.message.body.options.map { ($0, $0) }, card: card,
                                  disabled: model.pendingAnswers[q.id] != nil) { model.chooseAnswer(q, $0) }
        } else if q.isAllow {
            allowButtons(q)
        } else if previews.count == 1, let option = previews.first, let id = q.previewId(for: option) {
            preview(q, id: id, suggested: q.message.body.recommended == option)
            VStack(spacing: 12) {
                ForEach(q.message.body.options, id: \.self) { value in
                    optionButton(q, option: value, primary: value == option)
                }
            }
        } else if !previews.isEmpty {
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 8), GridItem(.flexible())], alignment: .leading, spacing: 12) {
                ForEach(q.message.body.options, id: \.self) { option in
                    VStack(alignment: .leading, spacing: 8) {
                        Text(previewHeading(option)).themeFont(17, .semibold)
                        if let id = q.previewId(for: option) {
                            preview(q, id: id, suggested: q.message.body.recommended == option)
                        }
                        optionButton(q, option: option, title: "Choose " + previewHeading(option))
                    }
                }
            }
        } else {
            // One button style: the suggested (else the first) answer filled, the others outlined.
            let primary = AnswerButtonRules.primary(q.message.body.options, recommended: q.message.body.recommended)
            ChoiceRow {
                ForEach(q.message.body.options, id: \.self) { option in choiceButton(q, option: option, primary: option == primary) }
            }
        }
        CardFootRow { ownWaysOut(q) } end: { timeText }
    }

    private var timeText: some View { Text(ChatBuilder.bubbleTime(item.at, underDayHeading: underDayHeading)).themeFont(13).foregroundStyle(Theme.muted) }

    @ViewBuilder private func ownWaysOut(_ q: Question) -> some View {
        if !isStale, item.answer == nil, ConversationRules.showsWriteOwn(q) {
            Button { onWriteOwn(q) } label: {
                Text(q.message.body.requestCard == nil ? "Write your own" : "Change").themeFont(15).foregroundStyle(Theme.brand)
                    .frame(minHeight: 44)
            }.buttonStyle(.plain).accessibilityIdentifier("question-write-own")
                .disabled(model.pendingAnswers[q.id] != nil)
        }
        if !isStale, item.answer == nil, QuestionCardRules.showsDiscard(q) {
            // ORCH-3336: the dashboard's Discard (docs/wording.md): the question no longer matters; Undo as for an answer
            Button { model.chooseDiscard(q) } label: {
                Text("Discard").themeFont(15).foregroundStyle(Theme.muted)
                    .frame(minHeight: 44)
            }.buttonStyle(.plain).accessibilityIdentifier("question-discard")
                .accessibilityHint("Closes this question without an answer. The helper is told.")
                .disabled(model.pendingAnswers[q.id] != nil)
        }
    }

    /// Wants-to cards: Allow once (filled) · No · More; "Always" and its scope wait behind More (round 2 challenge, §5.5).
    @ViewBuilder private func allowButtons(_ q: Question) -> some View {
        let split = AnswerButtonRules.allowSplit(q.message.body.options)
        ChoiceRow {
            ForEach(split.shown, id: \.self) { option in choiceButton(q, option: option, primary: option == split.shown.first) }
            if !split.more.isEmpty {
                Menu {
                    ForEach(split.more, id: \.self) { option in
                        Button(label(q, option)) { model.chooseAnswer(q, option) }.accessibilityIdentifier("answer-\(option)")
                    }
                } label: { Text("More") }
                    .buttonStyle(ChoiceButtonStyle()).disabled(model.pendingAnswers[q.id] != nil)
                    .accessibilityIdentifier("answer-more").accessibilityHint("Always allow, with what it covers")
            }
        }
    }

    private func choiceButton(_ q: Question, option: String, primary: Bool) -> some View {
        let pending = model.pendingAnswers[q.id]
        let text = label(q, option)
        let recommended = q.message.body.recommended == option
        return Button { model.chooseAnswer(q, option) } label: {
            HStack(spacing: 6) {
                if pending == option { Image(systemName: "checkmark").accessibilityHidden(true) }
                Text(text).fixedSize(horizontal: false, vertical: true)
            }
        }.buttonStyle(ChoiceButtonStyle(primary: primary, faded: pending != nil && pending != option))
            .disabled(pending != nil).accessibilityLabel(text + (recommended ? ", recommended" : ""))
            .accessibilityValue(pending == option ? "Selected" : "").accessibilityIdentifier("answer-\(option)")
    }

    private func previewHeading(_ option: String) -> String { QuestionCardRules.previewHeading(option) }

    /// A full-row button; "Suggested" is a small tag above it, never inside it.
    private func optionButton(_ q: Question, option: String, title: String? = nil, primary: Bool = false) -> some View {
        let pending = model.pendingAnswers[q.id]
        let recommended = q.message.body.recommended == option
        let text = title ?? label(q, option)
        return VStack(alignment: .leading, spacing: 4) {
            if recommended {
                // VoiceOver hears ", recommended" on the button itself.
                Text("Suggested").themeFont(13, .medium).foregroundStyle(Theme.brand).accessibilityHidden(true)
            }
            Button { model.chooseAnswer(q, option) } label: {
                HStack(spacing: 6) {
                    if pending == option { Image(systemName: "checkmark").accessibilityHidden(true) }
                    Text(text).fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity)
            }.buttonStyle(ChoiceButtonStyle(primary: primary || recommended, faded: pending != nil && pending != option))
                .disabled(pending != nil).accessibilityLabel(text + (recommended ? ", recommended" : ""))
                .accessibilityValue(pending == option ? "Selected" : "").accessibilityIdentifier("answer-\(option)")
        }
    }

    private func selectedChip(_ q: Question, answer: String, checked: Bool = true) -> some View {
        HStack(spacing: 8) {
            if checked { Image(systemName: "checkmark") }
            Text(label(q, answer))
        }.themeFont(15).padding(.horizontal, 12).padding(.vertical, 10).frame(minHeight: 44)
            .background(Theme.surface3, in: RoundedRectangle(cornerRadius: Theme.Radius.s, style: .continuous))
            .accessibilityElement(children: .ignore).accessibilityLabel(label(q, answer))
            .accessibilityValue(checked ? "Selected" : "")
    }

    private func answered(_ q: Question, answer: String) -> some View {
        let hasOptions = !q.message.body.options.isEmpty
        return VStack(alignment: .leading, spacing: 8) {
            // "" = answered on the computer and the value is unknown: no chip rather than an error text.
            if !answer.isEmpty { selectedChip(q, answer: answer) }
            if !q.message.body.options.isEmpty {
                Button {
                    withAnimation(Motion.quick(reduceMotion)) { showOther.toggle() }
                } label: {
                    Text(showOther ? "Hide other options" : "Show other options").themeFont(15, .medium)
                        .foregroundStyle(Theme.brand).frame(minHeight: 44).contentShape(Rectangle())
                }.accessibilityIdentifier("question-show-other").accessibilityValue(showOther ? "Expanded" : "Collapsed")
                if showOther {
                    FlowLayout(spacing: 12) {
                        ForEach(q.message.body.options, id: \.self) { option in
                            selectedChip(q, answer: option, checked: option == answer)
                                .foregroundStyle(option == answer ? Theme.text : Theme.muted)
                        }
                    }
                }
            }
            if model.answeredElsewhere.contains(q.id) {
                HStack(spacing: 4) {
                    Text("Answered on your computer")
                    if let at = model.answeredElsewhereAt[q.id] { Text(ShellTime.clock(at)) }
                }.themeFont(13).foregroundStyle(Theme.muted).frame(minHeight: 44, alignment: .leading)
            }
        }.accessibilityElement(children: .contain).accessibilityIdentifier("answered-\(q.id)")
            .accessibilityAction(named: showOther ? "Hide other options" : "Show other options") { if hasOptions { showOther.toggle() } }
    }

    /// Under the chosen answer while it travels: Sending… or Waiting to send (offline; it goes when the phone is back).
    private func sendingLine(_ status: AnswerStatus) -> some View {
        HStack(spacing: 8) {
            if status == .waiting { Image(systemName: "clock") } else { ProgressView().tint(Theme.muted) }
            Text(status == .waiting ? "Waiting to send" : "Sending…")
        }.themeFont(13).foregroundStyle(Theme.muted)
    }

    private func notSentLine(_ clientId: String) -> some View { NotSentRetryLine(clientId: clientId) }

    private func attachment(_ q: Question, id: String) -> TicketSnapshot.Attachment? {
        cardTicket(q)?.view?.attachments.first { $0.id == id }
    }

    private func preview(_ q: Question, id: String, suggested: Bool) -> some View {
        OptionPreview(artifact: attachment(q, id: id), id: id, suggested: suggested, onOpen: onOpenArtifact)
    }
}

/// The picture of one option (a file of the ticket) with its name and Open: on the older card and on a feed request.
struct OptionPreview: View {
    let artifact: TicketSnapshot.Attachment?
    let id: String
    let suggested: Bool
    var onOpen: (String) -> Void
    static func kindWords(_ a: TicketSnapshot.Attachment?) -> String {
        switch a?.kind {
        case "image": "Picture"
        case "file": a?.name?.lowercased().hasSuffix(".pdf") == true ? "PDF" : "File"
        case "link", "pr", "commit": "Link"
        default: "Web page preview"
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // on top of a clear box: a wide picture fills its column and never makes it wider (it covered the next option)
            Color.clear.frame(maxWidth: .infinity).frame(height: 160).overlay {
                if let blob = artifact?.blobId, !blob.isEmpty { BlobImage(id: blob) }
                else {
                    Text("Preview").themeFont(15).foregroundStyle(Theme.muted)
                        .frame(maxWidth: .infinity, maxHeight: .infinity).background(Theme.surface3)
                }
            }.clipped().accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(artifact?.label ?? "Preview").themeFont(15, .semibold)
                Text(Self.kindWords(artifact)).themeFont(13).foregroundStyle(Theme.muted)
                Button { onOpen(id) } label: {
                    Text("Open ↗").themeFont(13, .semibold).foregroundStyle(Theme.brand)
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading).contentShape(Rectangle())
                }.accessibilityLabel("Open \(artifact?.label ?? "preview")").accessibilityIdentifier("question-preview-\(id)")
            }.padding(8)
        }.frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.surface2).clipShape(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: Theme.Radius.m, style: .continuous).stroke(suggested ? Theme.brand : Theme.border))
    }
}

/// A refused answer (ORCH-3434): the card or bar is open again with "Not sent · Try again". Try again sends the same
/// answer again (same client_id, so the relay never takes it twice); choosing another option drops the refused one.
struct NotSentRetryLine: View {
    /// What Try again does; nil = the outbox sends `clientId` again.
    private let again: (@MainActor () async -> Void)?
    private let clientId: String
    init(clientId: String) { self.clientId = clientId; again = nil }
    init(again: @escaping @MainActor () async -> Void) { clientId = ""; self.again = again }
    @Environment(AppModel.self) private var model
    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: "exclamationmark.circle").foregroundStyle(Theme.danger).accessibilityHidden(true)
            Text(QuestionCardRules.notSent).foregroundStyle(Theme.danger).accessibilityIdentifier("answer-failed")
            Spacer(minLength: 0)
            Button { model.haptic(.light); Task { if let again { await again() } else { await model.retryAnswer(clientId) } } } label: {
                Text(QuestionCardRules.tryAgain).themeFont(15, .medium).foregroundStyle(Theme.brand)
                    .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
            }.accessibilityIdentifier("answer-retry")
        }.themeFont(13).buttonStyle(PressStyle()).accessibilityElement(children: .contain)
    }
}

/// Pure display rules for question cards (unit tested).
enum QuestionCardRules {
    /// Acronyms that keep their capitals even on a fully shouted card.
    static let acronyms: Set<String> = ["JSON", "HTML", "UUID", "CSV", "API", "URL", "PDF", "XML", "SQL", "HTTP", "HTTPS",
                                        "YAML", "UTC", "ISO", "ID", "UI", "CSS", "SVG", "PNG", "JPEG", "JPG", "GIF", "ZIP", "TXT", "AI", "OK"]

    static func previewHeading(_ option: String) -> String {
        option.hasPrefix("Version ") ? String(option.dropFirst("Version ".count)) : option
    }

    static let notSent = "Not sent"
    static let tryAgain = "Try again"

    /// The answer the card shows as chosen before the relay has it: the tapped one (undo window), else the one on its way.
    /// A refused one shows none: the card is open again (ORCH-3434).
    static func shownAnswer(pending: String?, queued: String?, refused: Bool) -> String? {
        if let pending { return pending }
        return refused ? nil : queued
    }

    /// The plain answer line a Discard sends (contracts phone-discard-v1.json); old workspaces keep it as the answer text.
    static let discarded = "Discarded"

    /// A question of a ticket (`q<n>`): the only kind a Discard is sent for (relay-api.md "Discard on the phone").
    static func isTicketQuestion(_ questionId: String) -> Bool {
        questionId.count > 1 && questionId.first == "q" && questionId.dropFirst().allSatisfy { $0.isASCII && $0.isNumber }
    }

    /// Discard shows on a plain question card of a ticket: never on a permission, a ticket proposal, a review round or a card.
    static func showsDiscard(_ q: Question) -> Bool {
        isTicketQuestion(q.message.body.questionId) && q.message.ticket != nil && !q.isAllow && !q.isMakeTicket && !q.isReview
            && q.message.body.digest == nil
            && q.message.body.requestCard == nil   // ORCH-6261: Decline is the way to say no
    }

    /// What a button reads for an option: the allow wording for permissions, otherwise `optionText` among the card's options.
    static func label(_ q: Question, _ option: String) -> String {
        if q.isAllow { return option == "No" ? "Don't allow" : q.label(option) }
        if let card = q.message.body.card, q.message.body.options.isEmpty { return ReviewCard.liveWord(option, link: card.kind == .link) }
        return optionText(option, among: q.message.body.options)
    }

    /// Capitals carry meaning (JSON, NULL, DATE as a type), so an option is shown as sent. Only when every option on
    /// the card is shouted ("DATE" / "TIMESTAMP") do the words read in sentence case, and known acronyms stay.
    /// Only the label changes; the raw option is what the relay receives.
    static func optionText(_ option: String, among options: [String]) -> String {
        guard !options.isEmpty, options.allSatisfy(isShouted) else { return option }
        return option.split(separator: " ", omittingEmptySubsequences: false).enumerated().map { (i: Int, word: Substring) -> String in
            let w = String(word)
            if acronyms.contains(w.uppercased()) || !w.contains(where: \.isLetter) { return w }
            let lower = w.lowercased()
            return i == 0 ? lower.prefix(1).uppercased() + String(lower.dropFirst()) : lower
        }.joined(separator: " ")
    }

    /// All letters capital and at least one word that is not a known acronym ("TIMESTAMP" yes; "CSV", "Yes" no).
    static func isShouted(_ option: String) -> Bool {
        let letters = option.filter(\.isLetter)
        guard !letters.isEmpty, letters.allSatisfy(\.isUppercase) else { return false }
        return option.split(separator: " ").contains { w in w.contains(where: \.isLetter) && !acronyms.contains(String(w)) }
    }

    /// The one plain line of context the agent gave (the question title), when it adds something to the question.
    static func context(_ q: Question) -> String? {
        guard !q.isMakeTicket, !q.isReview, let title = q.message.body.title?.trimmingCharacters(in: .whitespacesAndNewlines),
              !title.isEmpty, title.caseInsensitiveCompare(q.message.body.text.trimmingCharacters(in: .whitespacesAndNewlines)) != .orderedSame
        else { return nil }
        return title
    }

    /// Visible countdown text; it does not depend on motion, so Reduce Motion still shows the sending state.
    static func sendingText(remaining: Double) -> String {
        "Sending in \(max(1, Int(remaining.rounded(.up)))) s"
    }

    static func announcesSelection(tappedAt: Date, now: Date) -> Bool { now.timeIntervalSince(tappedAt) < 0.5 }

    static func selectedAnnouncement(_ answer: String, seconds: Double) -> String {
        "\(answer) selected. Sending in \(max(1, Int(seconds.rounded(.up)))) seconds. Undo to change."
    }
}

/// "Sending in 2 s · Undo": a text countdown (also with Reduce Motion), the ring as an extra cue, and a VoiceOver announcement.
/// "✓ Sent" once the relay has this phone's answer, "✓✓ Accepted" once the workspace has written in the chat since (ORCH-3434).
private struct AnswerStatusLine: View {
    let status: AnswerStatus
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    var body: some View {
        HStack(spacing: 4) {
            if status == .accepted {
                HStack(spacing: 0) {
                    Image(systemName: "checkmark")
                    Image(systemName: "checkmark").offset(x: -5).padding(.trailing, -5)
                }.foregroundStyle(Theme.brand)
            } else {
                Image(systemName: "checkmark")
            }
            Text(status.text ?? "")
        }.themeFont(13).foregroundStyle(Theme.muted)
            .id(status.text).transition(reduceMotion ? .identity : .opacity)
            .animation(Motion.smooth(reduceMotion), value: status)
            .accessibilityElement(children: .ignore).accessibilityLabel(status.text ?? "")
            .accessibilityIdentifier(status == .accepted ? "answer-accepted" : "answer-sent")
    }
}

struct UndoCountdown: View {
    let answer: String
    let seconds: Double
    /// When the answer was tapped (AppModel.pendingAnswerAt), so scrolling away and back does not restart the count.
    let start: Date
    let undoId: String
    var onUndo: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            TimelineView(.periodic(from: start, by: 1)) { context in
                Text(QuestionCardRules.sendingText(remaining: seconds - context.date.timeIntervalSince(start)))
                    .themeFont(13).foregroundStyle(Theme.muted).accessibilityIdentifier("undo-countdown")
            }
            AnswerUndoRing(seconds: seconds, start: start)
            Spacer(minLength: 0)
            Button(action: onUndo) {
                Text("Undo").themeFont(15, .medium).foregroundStyle(Theme.brand)
                    .frame(minWidth: 44, minHeight: 44).contentShape(Rectangle())
            }.accessibilityLabel("Undo \(answer)").accessibilityIdentifier(undoId)
        }.onAppear {
            // Announce once, right after the tap; reappearing (scroll back, return to the chat) stays quiet.
            guard QuestionCardRules.announcesSelection(tappedAt: start, now: Date()) else { return }
            UIAccessibility.post(notification: .announcement, argument: QuestionCardRules.selectedAnnouncement(answer, seconds: seconds))
        }
    }
}

private struct AnswerUndoRing: View {
    let seconds: Double
    let start: Date
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var remaining: CGFloat = 1
    var body: some View {
        Circle().trim(from: 0, to: remaining).stroke(Theme.brand, style: StrokeStyle(lineWidth: 2, lineCap: .round))
            .rotationEffect(.degrees(-90)).frame(width: 16, height: 16).accessibilityHidden(true)
            .onAppear {
                guard !reduceMotion, seconds > 0 else { return }
                let left = max(0, seconds - Date().timeIntervalSince(start))
                var transaction = Transaction(); transaction.disablesAnimations = true
                withTransaction(transaction) { remaining = CGFloat(left / seconds) }
                withAnimation(.linear(duration: left)) { remaining = 0 }
            }
            .onChange(of: reduceMotion) { _, reduced in
                if reduced { var transaction = Transaction(); transaction.disablesAnimations = true
                    withTransaction(transaction) { remaining = 1 }
                }
            }
    }
}

/// Measures each chip at the available width, then wraps without clipping larger text.
struct FlowLayout: Layout {
    var spacing: CGFloat = 12

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        arrange(width: proposal.width, subviews: subviews).size
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        let result = arrange(width: bounds.width, subviews: subviews)
        for (index, rect) in result.frames.enumerated() {
            subviews[index].place(at: CGPoint(x: bounds.minX + rect.minX, y: bounds.minY + rect.minY),
                                 anchor: .topLeading, proposal: ProposedViewSize(rect.size))
        }
    }

    private func arrange(width: CGFloat?, subviews: Subviews) -> (size: CGSize, frames: [CGRect]) {
        let limit = width.flatMap { $0.isFinite ? max(0, $0) : nil } ?? .greatestFiniteMagnitude
        var x: CGFloat = 0, y: CGFloat = 0, rowHeight: CGFloat = 0, usedWidth: CGFloat = 0
        var frames: [CGRect] = []
        for view in subviews {
            let ideal = view.sizeThatFits(.unspecified)
            let size = view.sizeThatFits(ProposedViewSize(width: min(ideal.width, limit), height: nil))
            if x > 0 && x + size.width > limit { x = 0; y += rowHeight + spacing; rowHeight = 0 }
            frames.append(CGRect(x: x, y: y, width: size.width, height: size.height))
            usedWidth = max(usedWidth, x + size.width); rowHeight = max(rowHeight, size.height)
            x += size.width + spacing
        }
        return (CGSize(width: width.map { $0.isFinite ? $0 : usedWidth } ?? usedWidth, height: y + rowHeight), frames)
    }
}

/// Which answer is filled and which wait behind More (message standard §9: one button style, No always there,
/// Always behind More with its scope).
enum AnswerButtonRules {
    static func primary(_ options: [String], recommended: String?) -> String? {
        if let r = recommended, options.contains(r) { return r }
        return options.first
    }

    /// Permission answers: Once first, then No; Always (and any other) behind More.
    static func allowSplit(_ options: [String]) -> (shown: [String], more: [String]) {
        let once = options.filter { AnswerWord.parse($0) == .once || $0 == "Once" }
        let no = options.filter { AnswerWord.parse($0) == .no }
        let rest = options.filter { !once.contains($0) && !no.contains($0) }
        return (once + no, rest)
    }
}
