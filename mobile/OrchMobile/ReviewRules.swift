import Foundation

/// Review controls are scoped to the current ticket snapshot and an unanswered relay question.
/// What this phone answered to one result, and when the relay took it (ORCH-6358).
struct OwnReview: Codable, Equatable, Sendable {
    var words: String
    var at: Date
    /// The newest ones stay.
    static let keep = 200
}

enum ReviewRules {
    static func roundNumber(_ question: Question) -> Int? {
        let id = question.message.body.questionId
        guard id.hasPrefix("review-") else { return nil }
        let number = id.dropFirst("review-".count)
        // At most 9 digits: Int(...) of a huge number is nil and must never pass as a round.
        guard !number.isEmpty, number.count <= 9, number.allSatisfy({ $0 >= "0" && $0 <= "9" }) else { return nil }
        return Int(number)
    }

    /// A "review-…" id without a usable round number (e.g. 20 digits) is never picked; legacy ids keep round 0.
    private static func hasBadRound(_ question: Question) -> Bool {
        question.message.body.questionId.hasPrefix("review-") && roundNumber(question) == nil
    }

    static func reviewQuestion(ticket: Ticket?, workspaceId: String, ticketId: String,
                               questions: [Question], answers: [String: String]) -> Question? {
        guard let ticket, ticket.status == .review, ticket.workspace == workspaceId, ticket.ticket == ticketId else { return nil }
        return questions.filter {
            $0.message.from == workspaceId && $0.message.ticket == ticketId && $0.isReview && answers[$0.id] == nil && !hasBadRound($0)
        }.max {
            let lhsRound = roundNumber($0) ?? 0
            let rhsRound = roundNumber($1) ?? 0
            if lhsRound != rhsRound { return lhsRound < rhsRound }
            let a = ConversationRules.date($0.message.createdAt) ?? .distantPast
            let b = ConversationRules.date($1.message.createdAt) ?? .distantPast
            return a == b ? $0.id < $1.id : a < b
        }
    }

    // MARK: What the chat keeps of an answer (ORCH-6358)

    static let acceptedWords = "You accepted this"
    /// The top of the ticket until the workspace has answered (ORCH-6383).
    static let acceptedTop = "Accepted"
    private static let tracePrefix = "review-answer-"

    /// This phone's own answer to a result, as the ticket chat shows it: one quiet line for Accept, the words of a change
    /// request as the person's message. The workspace sends neither back as a chat line (it writes "Moved to Done" and
    /// "Asked for changes: ..." into the ticket's history, which the chat leaves out), so the phone keeps them. nil = not
    /// answered, answered somewhere else, or refused (the review bar says that and offers Try again).
    /// `waits`: the ticket is still in this round, so only the relay has the answer.
    static func trace(_ q: Question, own: OwnReview?, outbox: [OutboxItem], waits: Bool) -> ConvItem? {
        if let own { return trace(q.id, own.words, own.at, waits ? .sent : .delivered, asked: q.message.createdAt) }
        guard let item = outbox.first(where: { $0.kind == .answer && $0.questionMessageId == q.id && $0.verdict == nil }), item.isWaiting,
              let made = SharedISO.iso.date(from: item.createdAt) else { return nil }
        return trace(q.id, item.answer ?? "", made, .queued, asked: q.message.createdAt)
    }
    /// The same for a result that came through the feed. Its card stays (it names the result) and says the answer no second time.
    static func trace(_ r: RequestCard, own: OwnReview?) -> ConvItem? {
        guard r.isReview, let own else { return nil }
        // the workspace names another answer that counts (RequestAnswerRules.receipt, ORCH-5371): the card says so
        if let s = r.state, s.value == "answered", !s.fromRelay, s.reason?.isEmpty == false { return nil }
        return trace(r.id, own.words, own.at, r.state.map { $0.fromRelay || ["open", "read"].contains($0.value) } ?? true ? .sent : .delivered, asked: r.message.createdAt)
    }
    private static func trace(_ id: String, _ words: String, _ time: Date, _ receipt: Receipt, asked: String) -> ConvItem? {
        let text = words.trimmingCharacters(in: .whitespacesAndNewlines), accepted = text.lowercased() == "accept"
        // Accept on its way shows on the bar; the word "changes" alone asks for nothing
        guard !text.isEmpty, accepted ? receipt != .queued : !isReservedAnswer(text) else { return nil }
        // never above the result it answers, also when the computer's clock is ahead of the phone's
        let at = max(time, ConversationRules.date(asked) ?? time)
        var item = ConvItem(id: tracePrefix + id, at: SharedISO.iso.string(from: at), side: .me, text: accepted ? acceptedWords : text)
        if accepted { item.kind = .accepted } else { item.receipt = receipt }
        return item
    }
    static func isTrace(_ id: String) -> Bool { id.hasPrefix(tracePrefix) }

    /// Within ten minutes: the two clocks may differ, and the same words said later are another message.
    private static func near(_ a: String, _ b: String) -> Bool {
        guard let a = ConversationRules.date(a), let b = ConversationRules.date(b) else { return false }
        return abs(a.timeIntervalSince(b)) < 600
    }
    /// A workspace that does write the change request into its chat: the same words stand there once.
    static func withoutDoubles(_ items: [ConvItem]) -> [ConvItem] {
        guard items.contains(where: { isTrace($0.id) }) else { return items }
        return items.filter { own in
            guard isTrace(own.id), own.kind == .message else { return true }
            return !items.contains { $0.side == .me && $0.kind == .message && !isTrace($0.id) && $0.text == own.text && near($0.at, own.at) }
        }
    }

    /// These wire option words cannot describe requested changes.
    static func isReservedAnswer(_ text: String) -> Bool {
        ["accept", "changes"].contains(text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
    }
}
