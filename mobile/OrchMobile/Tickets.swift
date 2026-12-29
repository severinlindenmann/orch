import Foundation

/// "Your tickets": what the phone shows instead of a list of workspaces. Built from the updates feed
/// (`GET /v1/phone/updates`) plus the open questions, no second store.
struct Ticket: Identifiable, Equatable, Sendable {
    enum Status: Int, Comparable, Sendable {
        /// `needsYou` only with an open question or request for the person; `waiting` waits for something else: a time,
        /// another ticket, a pull request (ORCH-6276).
        case needsYou, review, working, waiting, paused, backlog, done
        static func < (a: Status, b: Status) -> Bool { a.rawValue < b.rawValue }
        var title: String {
            switch self { case .needsYou: "Needs your OK"; case .review: "Ready for review"; case .working: "Working on"; case .waiting: "Waiting"; case .paused: "Paused"; case .backlog: "Not started"; case .done: "Done" }
        }
        /// The ticket's own status word from `ticket_view.status` (open|ready|active|waiting|review|done|dropped). Unknown words: nil.
        init?(ticketStatus word: String?) {
            switch word {
            case "open", "ready": self = .backlog
            case "active": self = .working
            case "waiting": self = .waiting
            case "review": self = .review
            case "done", "dropped": self = .done
            default: return nil
            }
        }
    }
    let id: String
    let workspace: String
    let workspaceName: String
    let ticket: String?
    let title: String
    /// The newest line the workspace wrote about it ("where things stand").
    let text: String
    let status: Status
    /// failure and stopped are "Done" but get a different sign.
    let kind: String
    let at: String
    let question: Question?
    /// Display key like PIL-12 and the ticket snapshot, both optional (a workspace that does not send them yet).
    var key: String? = nil
    var view: TicketSnapshot? = nil

    /// First non-blank of the snapshot title, the title and the key (a blank title would give a blank chat row).
    var displayTitle: String {
        [view?.title, title, key].lazy.compactMap { $0 }
            .first { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.map(TitleTags.clean) ?? "Ticket"
    }

    /// One plain line under the title, from the update kind.
    var stateLine: String {
        let first = text.split(separator: " ").prefix(6).joined(separator: " ")
        switch status {
        case .needsYou: return "Needs your OK"
        case .working: return "Working on it"
        case .review: return "Ready for review"
        case .waiting: return "Waiting"
        case .paused: return "Paused"
        case .backlog: return "Not started"
        case .done:
            switch kind {
            case "failure": return first.isEmpty ? "Did not work" : "Did not work — \(first)"
            case "stopped": return "Stopped"
            default: return first.isEmpty ? "Done" : "Done — \(first)"
            }
        }
    }

    var symbol: String {
        switch status {
        case .needsYou: "exclamationmark.circle.fill"
        case .working: "circle.dotted"
        case .review: "eye.circle.fill"
        case .waiting: "clock"
        case .paused: "pause.circle"
        case .backlog: "circle"
        case .done: kind == "failure" || kind == "stopped" ? "xmark.circle.fill" : "checkmark.circle.fill"
        }
    }
}

enum QuestionClosing {
    /// Ids of open questions the ticket has moved past: a newer update of the same ticket carries a status that is not
    /// "waiting" (active, review, done, ...), so the question was answered or closed elsewhere (on the computer).
    static func closedByTicket(questions: [Question], updates: [TicketUpdate], answers: [String: String], pending: Set<String> = []) -> [String] {
        questions.compactMap { q in
            guard !q.isMakeTicket, answers[q.id] == nil, !pending.contains(q.id), let t = q.message.ticket else { return nil }
            let newer = updates.filter { $0.workspace == q.message.from && $0.ticket == t && $0.at > q.message.createdAt && $0.ticketView?.status != nil }
            guard let last = newer.max(by: { $0.at < $1.at }), let st = Ticket.Status(ticketStatus: last.ticketView?.status) else { return nil }
            // A review question stays open only while the ticket is in Review (accepted or changed on the computer closes it).
            if q.isReview { return st == .review ? nil : q.id }
            guard st != .waiting else { return nil }
            return q.id
        }
    }
}

enum TicketBuilder {
    static func status(forKind kind: String) -> Ticket.Status {
        switch kind {
        case "question": .needsYou
        case "result", "failure", "stopped": .done
        default: .working   // ack, working, note
        }
    }

    /// Open questions win: a ticket with an unanswered question is "Needs you" whatever its last update said.
    /// `asking`: the tickets ("<workspace>|<ticket>") with an open request or command card of the feed; a waiting ticket
    /// needs the person only with one of those or a question.
    static func build(updates: [TicketUpdate], questions: [Question], answers: [String: String], asking: Set<String> = []) -> [Ticket] {
        var byKey: [String: Ticket] = [:]
        for u in updates {
            let key = "\(u.workspace)|\(u.ticket)"
            let statusView = u.ticketView?.overlaid(on: byKey[key]?.view)
            let view = (statusView ?? byKey[key]?.view)?.keepingChat(of: byKey[key]?.view).keepingLinkKeys(of: byKey[key]?.view)
            let text = u.ticketView?.light == true && u.text.isEmpty ? (byKey[key]?.text ?? u.text) : u.text
            var st = status(forKind: u.kind)
            if st == .needsYou { st = .working }   // only a real open question counts (below)
            // The ticket's own status (when the snapshot carries a known one) decides, whatever the note's kind: an agent's
            // "done" arrives as review, a person's Done as done. The update kind only decides for old snapshots without a status (failure and stopped keep their own sign when the ticket is done).
            if let own = Ticket.Status(ticketStatus: statusView?.status) { st = own }
            // An update without a snapshot (a plain note) does not undo a settled Review/Done the last snapshot said
            // (otherwise a review ticket turns Working and the review bar disappears). Other statuses keep the update kind.
            else if statusView == nil, let own = Ticket.Status(ticketStatus: view?.status), own == .review || own == .done { st = own }
            // "active" without a running agent (an answer on the dashboard moved it on, nobody started a run): the
            // snapshot says no agent runs, so the phone never claims "Claude is working" (owner 8 Nov, IMG_6626).
            if st == .working, statusView?.running == false { st = .backlog }
            // A ticket that was started and is now idle is Paused.
            if let view = statusView, view.started == true,
               view.status == "ready" || view.status == "open" || (view.status == "active" && view.running == false) {
                st = .paused
            }
            if st == .waiting, asking.contains(key) { st = .needsYou }
            byKey[key] = Ticket(id: key, workspace: u.workspace, workspaceName: u.workspaceName, ticket: u.ticket,
                                title: view?.title ?? u.title ?? u.text, text: text, status: st, kind: u.kind, at: u.at, question: nil,
                                key: u.key, view: view)
        }
        for q in questions where !q.isReview && !q.isMakeTicket && answers[q.id] == nil {
            let m = q.message
            let key = m.ticket.map { "\(m.from)|\($0)" } ?? "q|\(q.id)"
            let old = byKey[key]
            byKey[key] = Ticket(id: key, workspace: m.from, workspaceName: q.workspaceName, ticket: m.ticket,
                                title: m.body.title ?? old?.title ?? m.body.text, text: m.body.text, status: .needsYou,
                                kind: "question", at: m.createdAt, question: q, key: m.key ?? old?.key, view: old?.view)
        }
        return byKey.values.sorted { ($0.status, $1.at) < ($1.status, $0.at) }
    }

    /// The tickets whose chat holds an open card of the feed. `answered`: requests this phone answered already.
    static func asking(requests: [RequestCard], commands: [CommandCard], answered: Set<String>, known: Set<String>) -> Set<String> {
        let chats = requests.filter { $0.needsOK && !answered.contains($0.id) }.map { V2Place.conversation($0.message, workspaces: known) }
            + commands.filter(\.isOpen).map { V2Place.conversation($0, workspaces: known) }
        return Set(chats.compactMap { chat in chat.ticket.map { chat.workspace + "|" + $0 } })
    }
}


/// Test-run tags in front ("[R] ", "[E2E] ") and machine stamps at the end ("[1731400000]", "[2026-11-12T10:00Z]") are not part of
/// a title: hidden like the dashboard does (its `clean()` in app.js). A title that is only tags stays as it is.
enum TitleTags {
    private static let head = try! NSRegularExpression(pattern: #"^(?:\s*\[[^\]\n]{1,24}\]\s*)+"#)
    private static let tail = try! NSRegularExpression(pattern: #"(?:\s*\[(?:\d{4,}|\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+)?(?:Z|[+-]\d{2}:?\d{2})?|\d{8}T?\d{0,6}Z?)\])+\s*$"#)
    static func clean(_ title: String) -> String {
        // Both patterns need a "[": without one the regexes change nothing (ORCH-3434: two regex runs per chat title on
        // every list rebuild were most of a second with 6 000 chats).
        guard title.contains("[") else {
            let out = title.trimmingCharacters(in: .whitespacesAndNewlines)
            return out.isEmpty ? title : out
        }
        cacheLock.lock(); let hit = cache[title]; cacheLock.unlock()
        if let hit { return hit }
        func strip(_ r: NSRegularExpression, _ s: String) -> String { r.stringByReplacingMatches(in: s, range: NSRange(s.startIndex..., in: s), withTemplate: "") }
        let out = strip(tail, strip(head, title)).trimmingCharacters(in: .whitespacesAndNewlines)
        let result = out.isEmpty ? title : out
        cacheLock.lock(); if cache.count > 2000 { cache.removeAll() }; cache[title] = result; cacheLock.unlock()
        return result
    }
    nonisolated(unsafe) private static var cache: [String: String] = [:]
    private static let cacheLock = NSLock()
}
