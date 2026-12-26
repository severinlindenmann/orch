import Foundation

/// "Sorted for you" on the phone (ORCH-3430; contracts/relay-api.md, vectors/sorted-phone-v1.json `phone`). Pure rules:
/// under each of this phone's General texts, the line the workspace sent says where it went and why, with Move; when
/// orch is not sure, one "Where does this go?" card instead. The words are the dashboard's (ORCH-3060).
enum SortedRules {
    /// A Move goes to a ticket id, to Chat or to a new ticket.
    static func isMoveTarget(_ to: String) -> Bool {
        to == "chat" || to == "new" || to.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil
    }

    /// A place's name: its title, else its key, else "a ticket"; Chat for Chat.
    static func name(_ p: SortedPlace) -> String {
        guard p.isTicket else { return ConversationRules.generalName }
        let t = (p.title ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? (p.key ?? "a ticket") : t
    }

    /// The quiet line ("→ Added to <title> · KEY · why"), nil when there is nothing to show (or the card shows instead).
    static func line(_ s: SortedLine) -> String? {
        if s.unsure == true { return nil }
        let why = (s.why ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if s.where.isTicket {
            var parts = ["→ Added to " + name(s.where)]
            if let k = s.where.key, !k.isEmpty { parts.append(k) }
            if !why.isEmpty { parts.append(why) }
            return parts.joined(separator: " · ")
        }
        // the computer names its own page "Chat" in this one reason; here the text stands in General chat (ORCH-6216)
        return why.isEmpty ? nil : "→ General chat · " + (why == "kept in Chat by you" ? "kept here by you" : why)
    }

    static func showsMove(_ s: SortedLine) -> Bool { line(s) != nil }

    /// The "Where does this go?" card: its note and the tickets it offers (New ticket and Keep in General chat always follow).
    static func card(_ s: SortedLine) -> (note: String, options: [SortedPlace])? {
        guard s.unsure == true else { return nil }
        let note = s.why == "orch is not sure" ? "orch is not sure" : "Best guess first"
        return (note, Array((s.options ?? []).filter(\.isTicket).prefix(3)))
    }

    /// What the Move sheet offers: orch's own options first, then the workspace's other open topics (newest work first),
    /// never the place the text is on now. `query` filters by title or key (case and accent blind).
    static func moveTargets(_ s: SortedLine, topics: [(ticket: String, key: String?, title: String)], query: String = "") -> [SortedPlace] {
        let here = s.where.ticket
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
        func hit(_ p: SortedPlace) -> Bool {
            guard !q.isEmpty else { return true }
            return [p.title ?? "", p.key ?? ""].contains { $0.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil).contains(q) }
        }
        var out: [SortedPlace] = [], seen = Set<String>()
        let best = q.isEmpty ? (s.options ?? []).filter(\.isTicket) : []
        let rest = topics.map { SortedPlace(kind: "ticket", ticket: $0.ticket, key: $0.key, title: $0.title) }
        for p in best + rest where p.ticket != here && hit(p) {
            guard let t = p.ticket, seen.insert(t).inserted else { continue }
            out.append(p)
        }
        return Array(out.prefix(q.isEmpty ? 3 : 6))
    }

    /// The words after a Move is chosen (the dashboard's toast words).
    static func movedText(to: String, label: String) -> String {
        to == "chat" ? "Kept in General chat" : to == "new" ? "Made a new ticket" : "Moved to " + label
    }

    /// A Move that was sent waits this long for the workspace's new line; then the old line shows again.
    static let moveWait: TimeInterval = 60
}
