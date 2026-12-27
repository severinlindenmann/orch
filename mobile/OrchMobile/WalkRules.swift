import Foundation

/// From one answer to the next (ORCH-6361): after an answer in a chat, a bar above its message box names the next one
/// that needs the person, in the order of Needs you.
enum WalkRules {
    /// The chat this phone just answered in, and when: a chat opened after that starts without the bar.
    struct Answered: Equatable, Sendable { let chat: ConversationID; var at = Date() }

    struct Next: Equatable {
        let id: String
        let chat: ConversationID
        let kind: String
        /// How many still need the person, this one with them.
        let left: Int
    }

    /// `busy`: answered here already, on their way or in their undo time. nil = nothing left, or this chat itself still
    /// holds something open: that comes first.
    static func next(_ list: NeedsYouRules.List, after chat: ConversationID, busy: Set<String>) -> Next? {
        let open = list.holds.filter { !busy.contains($0.id) }.map { (id: $0.id, chat: $0.conversation, kind: $0.kind) }
            + list.results.filter { !busy.contains($0.id) }.map { (id: $0.id, chat: $0.conversation, kind: "Result") }
        guard !open.contains(where: { $0.chat == chat }), let first = open.first else { return nil }
        return Next(id: first.id, chat: first.chat, kind: first.kind, left: open.count)
    }

    static func count(_ n: Int) -> String { n == 1 ? "1 more needs you" : "\(n) more need you" }
    static let button = "Next"
}

/// Why an answer is suggested (ORCH-6361): "Suggested: TIMESTAMP. The old files carry a time of day." No reason, no line.
enum SuggestionRules {
    struct Line: Equatable { let option: String; let reason: String
        var lead: String { "Suggested: " + option + (option.last.map { ".!?".contains($0) } == true ? "" : ".") }
    }
    static let maxReason = 200

    static func line(option: String?, because: String?) -> Line? {
        guard let option, !option.isEmpty else { return nil }
        let reason = (because ?? "").split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        guard !reason.isEmpty else { return nil }
        return Line(option: option, reason: reason.count > maxReason ? String(reason.prefix(maxReason - 1)) + "…" : reason)
    }
    static func line(_ q: Question) -> Line? {
        let body = q.message.body
        guard !q.isReview, body.requestCard == nil, let option = body.recommended, body.options.contains(option) else { return nil }
        return line(option: QuestionCardRules.label(q, option), because: body.because)
    }
    static func line(_ card: RequestCard) -> Line? {
        guard !card.isReview, card.workspaceRequest == nil else { return nil }
        return line(option: card.options.first(where: \.recommended)?.text, because: card.message.raw["body"]?["because"]?.string)
    }
}

/// What an empty Needs you shows (ORCH-6361): what is worked on now and what was finished today.
enum IdleRules {
    static let workingTitle = "Working now", finishedTitle = "Finished today"
    static let most = 3

    struct Row: Equatable, Identifiable {
        let workspace: String, ticket: String, key: String?, title: String, at: String
        let line: TicketStepWords.Line?
        var id: String { workspace + "|" + ticket }
    }
    struct Lists: Equatable {
        var working: [Row] = [], finished: [Row] = []
        var isEmpty: Bool { working.isEmpty && finished.isEmpty }
    }

    /// `shown`: the workspaces not hidden on this phone. `erased`: chats deleted here, as in the Tickets list.
    static func lists(_ tickets: [Ticket], shown: Set<String>, erased: [String: String], now: Date, calendar: Calendar = .current,
                      reachable: (String) -> Bool) -> Lists {
        var seen = Set<String>(), out = Lists()
        for t in tickets.sorted(by: { ($0.at, $1.id) > ($1.at, $0.id) }) where shown.contains(t.workspace) {
            guard let id = t.ticket, t.at > (erased[ReadState.ticketKey(t.workspace, id)] ?? ""), seen.insert(t.workspace + "|" + id).inserted else { continue }
            let status = TopicStatus(t)
            func row(_ line: TicketStepWords.Line?) -> Row { Row(workspace: t.workspace, ticket: id, key: t.key, title: t.displayTitle, at: t.at, line: line) }
            if status == .working, out.working.count < most {
                out.working.append(row(TicketStepWords.line(status, view: t.view, reachable: reachable(t.workspace))))
            } else if status == .done, out.finished.count < most, let at = ShellTime.date(t.at), calendar.isDate(at, inSameDayAs: now) {
                out.finished.append(row(nil))
            }
        }
        return out
    }
}

extension AppModel {
    func walked(_ chat: ConversationID) { walkFrom = WalkRules.Answered(chat: chat) }
    /// Answered here, whatever became of it so far.
    private var answeredHere: Set<String> {
        Set(pendingAnswers.keys).union(queuedAnswers.keys).union(sendingAnswers).union(v2Chosen.keys).union(v2Pending.keys)
            .union(v2.requests.keys.filter(waitsForConnection))
            .union(outbox.items.compactMap { $0.feedAnswer != nil && $0.isWaiting ? $0.questionMessageId : nil })
    }
    /// The bar of this chat, opened at `opened`; nil = nothing was answered in it since, or nothing is left.
    func nextNeed(after chat: ConversationID, opened: Date) -> WalkRules.Next? {
        guard let from = walkFrom, from.chat == chat, from.at >= opened else { return nil }
        return WalkRules.next(needsYou, after: chat, busy: answeredHere)
    }
    func idleLists(now: Date = Date()) -> IdleRules.Lists {
        let data = chatData
        return IdleRules.lists(data.tickets, shown: Set(shownWorkspaces.map(\.id)), erased: data.erased, now: now) { self.away($0, now: now) == nil }
    }
}
