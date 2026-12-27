import Foundation

/// Where an answer of this phone is (ORCH-3434): the card shows it at once and checks with the relay in the back.
/// Undo window -> Sending -> Sent (the relay has it) -> Accepted (the workspace has acted since); offline it waits on
/// the phone, refused it shows Not sent with Try again and Discard.
enum AnswerStatus: Equatable, Sendable {
    case undo
    case sending
    case waiting
    case failed(clientId: String)
    case sent
    case accepted

    /// The short line under the answer on the card; nil while the undo row speaks for itself.
    var text: String? {
        switch self {
        case .undo: nil
        case .sending: "Sending…"
        case .waiting: "Waiting to send"
        case .failed: "Not sent"
        case .sent: "Sent"
        case .accepted: "Accepted"
        }
    }
}

enum AnswerStatusRules {
    /// One answer's state from what the phone knows. `answered`: the relay took it (or the card closed);
    /// `sentAt`: when this phone's answer reached the relay (nil = not from this phone or not known since a restart);
    /// `outbox`: the phone's queued copy, if any; `workspaceActedSince`: the workspace wrote in that chat after `sentAt`.
    static func status(pending: Bool, sending: Bool, outbox: OutboxItem?, answered: Bool, sentAt: Date?,
                       workspaceActedSince: Bool) -> AnswerStatus? {
        if answered {
            guard sentAt != nil else { return nil }
            return workspaceActedSince ? .accepted : .sent
        }
        if let o = outbox, o.sentMessageId == nil {
            if o.failure != nil { return .failed(clientId: o.clientId) }
            return sending ? .sending : .waiting
        }
        if sending { return .sending }
        if pending { return .undo }
        return nil
    }

    /// Did the workspace write in the question's chat after `since`? Messages are newest first, so the walk stops
    /// at the first older one (a long history costs nothing).
    static func workspaceActed(since: Date, workspace: String, ticket: String?, messages: [PhoneMessage],
                               updates: [TicketUpdate]) -> Bool {
        for m in messages {
            guard let at = date(m.message.createdAt) else { continue }
            if at <= since { break }
            if !m.fromPhone, m.message.from == workspace, m.message.ticket == ticket { return true }
        }
        guard let ticket else { return false }
        return updates.contains { u in
            u.workspace == workspace && u.ticket == ticket && (date(u.at).map { $0 > since } ?? false)
        }
    }

    static func date(_ iso: String) -> Date? { SharedISO.iso.date(from: iso) ?? SharedISO.isoFraction.date(from: iso) }
}

extension AppModel {
    /// The state the question card shows for this phone's answer to `q`.
    func answerStatus(_ q: Question) -> AnswerStatus? {
        let queued = outbox.items.first { $0.kind == .answer && $0.questionMessageId == q.id }
        let sentAt = answerSentAt[q.id]
        let answered = answers[q.id] != nil && !answeredElsewhere.contains(q.id)
        let acted = answered && sentAt.map {
            AnswerStatusRules.workspaceActed(since: $0, workspace: q.message.from, ticket: q.message.ticket, messages: messages, updates: updates)
        } == true
        return AnswerStatusRules.status(pending: pendingAnswers[q.id] != nil, sending: sendingAnswers.contains(q.id), outbox: queued,
                                        answered: answered, sentAt: sentAt, workspaceActedSince: acted)
    }

    /// Not sent: try the same answer again (same client_id, so the relay never takes it twice).
    func retryAnswer(_ clientId: String) async {
        outbox.retry(clientId)
        await flushAnswers()
    }

    /// Not sent: drop it; the card shows the options again. Words typed with files go back to the message box (ORCH-6312).
    func discardAnswer(_ clientId: String) {
        let item = outbox.item(clientId: clientId)
        outbox.discard(clientId)
        guard let item, let words = item.typedWords else { return }
        putBack(words, in: item.ticket.map { .topic(workspace: item.workspace, ticket: $0) } ?? .general(workspace: item.workspace))
    }

    /// The answer with files to a feed question that is kept on this phone: on its way, or not sent.
    func keptAnswer(to cardId: String) -> OutboxItem? { outbox.items.first { $0.feedAnswer != nil && $0.questionMessageId == cardId } }
}
