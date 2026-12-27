import Foundation

// Find a ticket (ORCH-5923, relay-api.md "Find a ticket"): the phone holds only the newest tickets, so its search also
// asks the computers. This file is the pure part: what is asked, which computers, what their answers hold and the words
// on the screen. AppModel+Find.swift sends and waits, Views/OlderTicketsSection.swift shows it.

/// `body.find` (message.schema.json `find`): one line of words.
struct FindWords: Codable, Sendable, Equatable {
    var words: String
    var isValid: Bool { TicketFindRules.words(words) == words }
}

/// One ticket a computer found. Only what the list shows; its page is loaded when it is opened.
struct FoundTicket: Codable, Equatable, Sendable, Identifiable {
    var workspace: String
    var ticket: String
    var key: String?
    var title: String
    var status: String
    /// When it was finished, else when it last changed.
    var at: String
    var id: String { workspace + "|" + ticket }
}

/// One workspace's answer (`state` `found`) to the search with client_id `find`.
struct FoundAnswer: Codable, Equatable, Sendable {
    var find: String
    var workspace: String
    var hits: [FoundTicket]
    var more: Int
    var at: String

    /// The newest answers the phone keeps.
    static let keep = 12

    init?(_ m: V2Message) {
        guard let f = m.state?["found"], let id = f["find"]?.string, SendRequest.isClientId(id), case .array(let list)? = f["hits"] else { return nil }
        find = id.lowercased(); workspace = m.from; at = m.createdAt
        more = max(0, f["more"]?.int ?? 0)
        hits = list.prefix(20).compactMap { h in
            guard let t = h["id"]?.string, t.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil,
                  let title = h["title"]?.string, !title.isEmpty, let status = h["status"]?.string, let when = h["at"]?.string else { return nil }
            return FoundTicket(workspace: m.from, ticket: t, key: h["key"]?.string, title: String(title.prefix(200)), status: status, at: when)
        }
    }
}

/// The search as the screen shows it.
struct TicketFind: Equatable, Sendable {
    enum Place: Equatable, Sendable {
        case asking, answered
        /// Not heard from for five minutes: not asked, named.
        case off
        /// Asked, and nothing came in time (or it could not be asked).
        case silent
        /// Its orch does not answer a search yet.
        case oldOrch
    }
    var words: String
    var startedAt: Date
    /// workspace id -> where it stands, in the order of the list.
    var places: [String: Place] = [:]
    var hits: [FoundTicket] = []
    /// How many more tickets match on the computers than they listed.
    var more = 0
    /// The workspaces hidden on this phone were asked too (the Tickets page).
    var withHidden = false
    /// The relay is older than the search: nothing is asked.
    var relayOld = false

    var asking: [String] { of(.asking) }
    func of(_ p: Place) -> [String] { places.filter { $0.value == p }.keys.sorted() }

    /// How long the phone waits before it says a computer did not answer (one busy with many tickets takes seconds).
    static let wait: Duration = .seconds(20)
    /// Asked once typing paused this long: later than the phone's own search, which costs nobody anything.
    static let typing: Duration = .milliseconds(600)
    /// The same words within this time show the answer the phone has.
    static let again: TimeInterval = 60
}

/// What a person typed in a search on this phone (ORCH-6358), matched as the computers match it (relay-api.md "Find a
/// ticket"): split at the spaces, every word must be there, in any order; capitals and accents do not matter.
struct SearchWords: Equatable, Sendable {
    let parts: [String]
    init(_ query: String) { parts = TicketFindRules.plain(query).split(whereSeparator: \.isWhitespace).map(String.init) }
    var isEmpty: Bool { parts.isEmpty }
    /// No words match nothing.
    func match(_ text: String) -> Bool {
        guard !parts.isEmpty else { return false }
        let text = TicketFindRules.plain(text)
        return parts.allSatisfy { text.contains($0) }
    }
}

enum TicketFindRules {
    static let minLetters = 2, maxLetters = 200
    /// A computer counts the other matches up to here: this many or more (relay-api.md Find a ticket).
    static let moreMax = 180

    /// The words as they are sent: one line, single spaces; nil when there is too little to ask for.
    static func words(_ query: String) -> String? {
        let cleaned = query.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) || CharacterSet.newlines.contains($0) ? " " : String($0) }.joined()
        let line = cleaned.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        let cut = String(line.prefix(maxLetters)).trimmingCharacters(in: .whitespaces)
        return cut.count >= minLetters ? cut : nil
    }

    /// Who is asked: every workspace on the phone's lists that is on and answers a search.
    static func start(_ words: String, workspaces: [Workspace], now: Date) -> TicketFind {
        var f = TicketFind(words: words, startedAt: now)
        let listed = workspaces.filter { $0.hidden != true && $0.can?.chat != false }
        guard !listed.isEmpty else { return f }
        if listed.allSatisfy({ $0.ticketSearch == nil }) { f.relayOld = true; return f }
        for w in listed {
            f.places[w.id] = w.ticketSearch != true ? .oldOrch : w.presence(now: now).isOnline ? .asking : .off
        }
        return f
    }

    /// The answers that came, put into the search. Only the workspace a search went to can answer it.
    static func take(_ find: TicketFind, sent: [String: String], answers: [String: FoundAnswer]) -> TicketFind {
        var f = find
        var hits = Dictionary(find.hits.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
        for (cid, ws) in sent where f.places[ws] == .asking {
            guard let a = answers[cid], a.workspace == ws else { continue }
            f.places[ws] = .answered
            f.more += a.more
            for h in a.hits { hits[h.id] = h }
        }
        f.hits = ordered(Array(hits.values), words: find.words)
        return f
    }

    static func plain(_ s: String) -> String { s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil) }

    /// As each computer orders its own (relay-api.md): the exact key, words in the title, the others; newest first in each.
    static func ordered(_ hits: [FoundTicket], words: String) -> [FoundTicket] {
        let asked = plain(words), parts = asked.split(separator: " ")
        func rank(_ h: FoundTicket) -> Int {
            if let k = h.key, plain(k) == asked { return 0 }
            let head = plain((h.key ?? "") + " " + h.title)
            return parts.allSatisfy { head.contains($0) } ? 1 : 2
        }
        return hits.map { ($0, rank($0)) }.sorted { ($0.1, $1.0.at, $0.0.id) < ($1.1, $0.0.at, $1.0.id) }.map(\.0)
    }

    /// Hits the phone does not already show: not in its own results, and not a chat the person deleted here since.
    static func new(_ hits: [FoundTicket], shown: Set<String>, erased: [String: String]) -> [FoundTicket] {
        hits.filter { h in !shown.contains(h.id) && h.at > (erased[ReadState.ticketKey(h.workspace, h.ticket)] ?? "") }
    }

    // MARK: words on the screen

    static let title = "Older, from your computers"

    /// "PIL-8 · Pilatus · Done 14 Mar"
    static func line(_ h: FoundTicket, workspace: String, now: Date = Date(), calendar: Calendar = .current) -> String {
        [h.key ?? "", workspace, state(h, now: now, calendar: calendar)].filter { !$0.isEmpty }.joined(separator: " · ")
    }
    static func state(_ h: FoundTicket, now: Date = Date(), calendar: Calendar = .current) -> String {
        switch h.status {
        case "done": return ["Done", day(h.at, now: now, calendar: calendar)].filter { !$0.isEmpty }.joined(separator: " ")
        case "dropped": return ["Stopped", day(h.at, now: now, calendar: calendar)].filter { !$0.isEmpty }.joined(separator: " ")
        case "active": return "Working on it"
        case "waiting": return "Waiting"   // one with an open question is on the phone already and is no hit (ORCH-6276)
        case "review": return "Ready for review"
        default: return "Not started"
        }
    }
    /// "14 Mar", with the year when it is another one.
    static func day(_ iso: String, now: Date, calendar: Calendar) -> String {
        guard let d = SharedISO.iso.date(from: iso) ?? SharedISO.isoFraction.date(from: iso) else { return "" }
        let same = calendar.component(.year, from: d) == calendar.component(.year, from: now)
        return SharedISO.formatter(same ? "d MMM" : "d MMM yyyy", localeId: "en_GB", timeZone: calendar.timeZone).string(from: d)
    }

    /// "Bank", "Bank and Home", "Bank, Home and Sales", "Bank, Home and 3 more"
    static func names(_ all: [String]) -> String {
        switch all.count {
        case 0: return ""
        case 1: return all[0]
        case 2, 3: return all.dropLast().joined(separator: ", ") + " and " + all.last!
        default: return "\(all[0]), \(all[1]) and \(all.count - 2) more"
        }
    }

    enum Note: Equatable, Sendable { case asking(String), line(String), again(String) }

    /// What is said under the hits: who is still asked, who is off, who did not answer, who needs an update.
    static func notes(_ f: TicketFind, name: (String) -> String) -> [Note] {
        if f.relayOld { return [.line("Your server needs an update before older tickets can be searched.")] }
        func who(_ p: TicketFind.Place) -> (names: String, many: Bool)? {
            let ids = f.of(p)
            return ids.isEmpty ? nil : (names(ids.map(name).sorted()), ids.count > 1)
        }
        var out: [Note] = []
        if let w = who(.asking) { out.append(.asking("Asking \(w.names)…")) }
        if f.more > 0, f.asking.isEmpty { out.append(.line("\(f.more < TicketFindRules.moreMax ? "\(f.more)" : "Many") more match. Add a word to find the right one.")) }
        if let w = who(.off) { out.append(.line("\(w.names) \(w.many ? "are" : "is") off, so \(w.many ? "their" : "its") older tickets are not searched.")) }
        if let w = who(.oldOrch) { out.append(.line("\(w.names) \(w.many ? "need" : "needs") an orch update before older tickets can be searched.")) }
        if let w = who(.silent) { out.append(.again("\(w.names) did not answer.")) }
        return out
    }

    /// Nothing anywhere: said only once every computer that was asked has answered. nil = say the phone's own words.
    static func nothing(_ f: TicketFind?) -> String {
        guard let f, f.of(.answered).isEmpty == false, f.asking.isEmpty else { return "No match on this phone." }
        return f.places.values.allSatisfy { $0 == .answered } ? "No match on this phone or your computers." : "No match on this phone or the computers that answered."
    }
}
