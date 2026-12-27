import Foundation

/// Review controls are scoped to the current ticket snapshot and an unanswered relay question.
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
    private static let tracePrefix = "review-answer-"

    /// This phone's own answer to a review round, as the ticket chat shows it: one quiet line for Accept, the words of a
    /// change request as the person's message. The workspace sends neither back as a chat line (it writes "Moved to Done"
    /// and "Asked for changes: ..." into the ticket's history, which the chat leaves out), so the phone keeps them. nil =
    /// not answered, answered somewhere else, or refused (the review bar says that and offers Try again).
    static func trace(_ q: Question, answer: String?, at sent: Date?, outbox: [OutboxItem], ticket: Ticket?) -> ConvItem? {
        let words: String, time: Date, receipt: Receipt
        if let answer, let sent {
            (words, time) = (answer, sent)
            // the relay has it; the workspace has it too once the ticket left this review
            receipt = ticket.map { TopicStatus($0) == .review } == true ? .sent : .delivered
        } else if answer == nil, let item = outbox.first(where: { $0.kind == .answer && $0.questionMessageId == q.id && $0.verdict == nil }), item.isWaiting,
                  let made = SharedISO.iso.date(from: item.createdAt) {
            (words, time, receipt) = (item.answer ?? "", made, .queued)
        } else { return nil }
        let text = words.trimmingCharacters(in: .whitespacesAndNewlines)
        let accepted = text.lowercased() == "accept"
        // Accept on its way shows on the bar; the word "changes" alone asks for nothing
        guard !text.isEmpty, accepted ? receipt != .queued : !isReservedAnswer(text) else { return nil }
        // never above the round it answers, also when the computer's clock is ahead of the phone's
        let asked = ConversationRules.date(q.message.createdAt) ?? time
        var item = ConvItem(id: tracePrefix + q.id, at: SharedISO.iso.string(from: max(time, asked)), side: .me, text: accepted ? acceptedWords : text)
        if accepted { item.kind = .accepted } else { item.receipt = receipt }
        return item
    }
    static func isTrace(_ id: String) -> Bool { id.hasPrefix(tracePrefix) }

    /// A workspace that does write the change request into its chat: the same words stand there once.
    static func withoutDoubles(_ items: [ConvItem]) -> [ConvItem] {
        guard items.contains(where: { isTrace($0.id) }) else { return items }
        return items.filter { own in
            guard isTrace(own.id), own.kind == .message else { return true }
            return !items.contains { $0.side == .me && $0.kind == .message && !isTrace($0.id) && $0.at >= own.at && $0.text == own.text }
        }
    }

    /// These wire option words cannot describe requested changes.
    static func isReservedAnswer(_ text: String) -> Bool {
        ["accept", "changes"].contains(text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
    }
}
