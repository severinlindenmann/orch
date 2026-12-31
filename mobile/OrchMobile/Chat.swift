import Foundation

/// The phone as a messenger: pure builders for the chats list, the workspace chat and the ticket chat.
/// Built from what the relay already returns (workspaces, messages, updates, questions); read state and search live on the phone only.

enum ChatRoute: Hashable {
    case workspace(String)
    case general(String)   // the General conversation of a workspace (debug `-open general:<ws>`)
    case generalDay(String, day: String)   // one past day of General chat, read only (a found message that is archived)
    case ticket(workspace: String, ticket: String)
    case starting(workspace: String, id: String)   // a topic just sent, not acked yet: opens at once, turns into the ticket in place
    case group(host: String, id: String)
    case groupHistory
    case newChat
    case newTopic(String)
    case info(workspace: String, ticket: String?)
    case files(workspace: String, ticket: String)   // everything a ticket shared, newest first (ORCH-6362)
    case space(workspace: String, id: String)   // ORCH-4413: the open questions of one Space
}

struct QueuedText: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let workspace: String
    let ticket: String?
    let text: String
    let at: String
    /// The phone id (credential) this text was written under; a different phone never sends it.
    var phone: String = ""
}

struct ChatItem: Identifiable, Equatable {
    enum Kind: Equatable {
        case mine(String, queued: Bool)
        case theirs(String, label: String?, sender: String? = nil)     // label: "RESULT" etc.; sender: "Claude · agent"
        case system(String)
        case card(Ticket)
        case question(Question)
        case attachment(TicketSnapshot.Attachment)
    }
    let id: String
    let at: String
    let kind: Kind
    var incoming: Bool {
        switch kind {
        case .theirs, .question, .attachment, .card: return true
        case .mine, .system: return false
        }
    }
}

struct TicketRow: Identifiable, Equatable {
    let ticket: Ticket
    let unread: Int
    var id: String { ticket.id }
}

struct RoomRow: Identifiable, Equatable {
    let workspace: Workspace
    let lastLine: String
    let lastAt: String?
    let unread: Int
    let openQuestions: Int
    let tickets: [TicketRow]
    var id: String { workspace.id }
}

/// What the person has actually seen: everything when the list is at the bottom, otherwise only up to the last
/// message on screen. Returns the time to mark read up to (nil: nothing new was seen). Items are oldest first.
enum ReadRules {
    typealias Line = (id: String, at: String, incoming: Bool)
    static func readUpTo(_ items: [Line], atBottom: Bool, lastVisibleId: String? = nil) -> String? {
        let shown: ArraySlice<Line>
        if atBottom { shown = items[...] }
        else if let lastVisibleId, let i = items.firstIndex(where: { $0.id == lastVisibleId }) { shown = items[...i] }
        else { return nil }
        return shown.filter(\.incoming).map(\.at).max()
    }
    /// The chat a question was asked in: its ticket's topic, else the workspace's General.
    static func conversation(of q: Question) -> ConversationID {
        q.message.ticket.map { .topic(workspace: q.message.from, ticket: $0) } ?? .general(workspace: q.message.from)
    }
}

/// Which message the last visit has seen, per chat. Client only.
struct ReadState: Equatable {
    private(set) var seen: [String: String] = [:]
    static func workspaceKey(_ ws: String) -> String { "ws:" + ws }
    static func ticketKey(_ ws: String, _ t: String) -> String { "t:\(ws)|\(t)" }
    mutating func markRead(_ chat: String, upTo at: String) { if (seen[chat] ?? "") < at { seen[chat] = at } }
    func unread(_ chat: String, in items: [ChatItem]) -> Int {
        let s = seen[chat] ?? ""
        return items.filter { $0.incoming && $0.at > s }.count
    }
    init(seen: [String: String] = [:]) { self.seen = seen }
}

struct SearchHit: Identifiable, Equatable {
    let id: String
    let route: ChatRoute
    let who: String
    let text: String
    let at: String
}

struct ChatSearchResult: Equatable {
    var chats: [TicketRow] = []
    var rooms: [RoomRow] = []
    var messages: [SearchHit] = []
    var isEmpty: Bool { chats.isEmpty && rooms.isEmpty && messages.isEmpty }
}

struct ChatData {
    var workspaces: [Workspace] = []
    var messages: [PhoneMessage] = []
    var tickets: [Ticket] = []
    var questions: [Question] = []      // every question seen, answered or not
    var answers: [String: String] = [:]
    var outbox: [QueuedText] = []
    /// Phone-local "Delete": chat key -> messages up to this time are hidden (ArchiveStore).
    var erased: [String: String] = [:]
    /// Finished tickets the phone keeps only a line of (ORCH-5789): search finds them, opening one fetches its page.
    var old: [String: OldTicket] = [:]

    func isOpen(_ q: Question) -> Bool { !q.isReview && !q.isMakeTicket && answers[q.id] == nil }
}

enum ChatBuilder {
    /// Plain-word label of an update kind, nil for ordinary ones.
    static func label(forKind kind: String?) -> String? {
        switch kind { case "result": "RESULT"; case "failure": "DID NOT WORK"; case "stopped": "STOPPED"; default: nil }
    }
    /// The label as it is shown: "Result", "Did not work", "Stopped" (docs/wording.md: no shouting).
    static func shownLabel(_ label: String) -> String { label.prefix(1) + label.dropFirst().lowercased() }

    private static func isMine(_ line: TicketSnapshot.Line) -> Bool {
        ["person", "you", "human", "me"].contains((line.role ?? line.by ?? "").lowercased())
    }

    // MARK: Workspace chat

    static func workspaceItems(_ ws: String, _ d: ChatData) -> [ChatItem] {
        var out: [ChatItem] = []
        let keyOf = Dictionary(d.tickets.filter { $0.workspace == ws }.compactMap { t in t.ticket.map { ($0, t) } }, uniquingKeysWith: { a, _ in a })
        // Send to orch (ORCH-4004): a share and the workspace's ack for it are no topic
        let drops = Set(d.messages.filter { $0.workspaceId == ws && $0.fromPhone && $0.message.body.isDrop }.map(\.id))
        for m in d.messages where m.workspaceId == ws {
            guard !(m.message.body.isSilentResult) else { continue }
            let msg = m.message
            if let u = msg.body.update {
                guard u.kind == "ack", !drops.contains(msg.replyTo ?? "") else { continue }   // the rest lives on the ticket card and in the ticket chat
                let key = msg.key ?? msg.ticket.flatMap { keyOf[$0]?.key }
                let title = u.title ?? msg.body.text
                out.append(ChatItem(id: "sys-" + m.id, at: msg.createdAt,
                                    kind: .system("Ticket started: " + [key, title].compactMap { $0 }.joined(separator: " · "))))
            } else if msg.ticket == nil {
                out.append(ChatItem(id: m.id, at: msg.createdAt, kind: m.fromPhone ? .mine(msg.body.text, queued: false) : .theirs(msg.body.text, label: nil)))
            }
        }
        for t in d.tickets where t.workspace == ws && t.ticket != nil { out.append(ChatItem(id: "card-" + t.id, at: t.at + "~", kind: .card(t))) }
        for q in d.questions where !q.isReview && !q.isMakeTicket && q.message.from == ws { out.append(ChatItem(id: q.id, at: q.message.createdAt, kind: .question(q))) }
        for q in d.outbox where q.workspace == ws && q.ticket == nil { out.append(ChatItem(id: "q-" + q.id, at: q.at, kind: .mine(q.text, queued: true))) }
        return out.sorted { ($0.at, $0.id) < ($1.at, $1.id) }
    }

    // MARK: Ticket chat

    /// `messages`: this ticket's messages when the caller sorted them already (the rooms list), else every message is read.
    static func ticketItems(_ ws: String, _ ticketId: String, _ d: ChatData, messages: [PhoneMessage]? = nil, ticket: Ticket?? = nil) -> [ChatItem] {
        var out: [ChatItem] = []
        let t = ticket ?? d.tickets.first { $0.workspace == ws && $0.ticket == ticketId }
        var seenText = Set<String>()
        for m in messages ?? d.messages where m.workspaceId == ws && m.message.ticket == ticketId {
            guard !(m.message.body.isSilentResult) else { continue }
            let msg = m.message
            seenText.insert(msg.body.text)
            if m.fromPhone { out.append(ChatItem(id: m.id, at: msg.createdAt, kind: .mine(msg.body.text, queued: false))); continue }
            if msg.body.update?.kind == "ack" || msg.body.update?.kind == "note" { continue }
            out.append(ChatItem(id: m.id, at: msg.createdAt, kind: .theirs(msg.body.text, label: label(forKind: msg.body.update?.kind))))
        }
        // History from the snapshot (last 30), without repeating a line an update text already shows.
        for (i, line) in (t?.view?.historyTail ?? []).suffix(30).enumerated() where !seenText.contains(line.text) {
            let at = line.at ?? "0000"
            out.append(ChatItem(id: "h\(i)-" + line.id, at: at, kind: isMine(line) ? .mine(line.text, queued: false) : .theirs(line.text, label: nil, sender: "Helper")))
        }
        for a in t?.view?.attachments ?? [] { out.append(ChatItem(id: "a-" + a.id, at: (a.at ?? t?.at ?? "0000") + "~", kind: .attachment(a))) }
        for q in d.questions where !q.isReview && !q.isMakeTicket && q.message.from == ws && q.message.ticket == ticketId { out.append(ChatItem(id: q.id, at: q.message.createdAt, kind: .question(q))) }
        for q in d.outbox where q.workspace == ws && q.ticket == ticketId { out.append(ChatItem(id: "q-" + q.id, at: q.at, kind: .mine(q.text, queued: true))) }
        return out.sorted { ($0.at, $0.id) < ($1.at, $1.id) }
    }

    // MARK: Chats list

    static func rooms(_ d: ChatData, read: ReadState) -> [RoomRow] {
        // Each ticket's messages sorted out once (ORCH-3276): one scan of every message per ticket froze the phone.
        var byTicket: [String: [PhoneMessage]] = [:]
        for m in d.messages { if let t = m.message.ticket { byTicket[m.workspaceId + "|" + t, default: []].append(m) } }
        var firstTicket: [String: Ticket] = [:]
        for t in d.tickets { if let id = t.ticket, firstTicket[t.workspace + "|" + id] == nil { firstTicket[t.workspace + "|" + id] = t } }
        return d.workspaces.map { w in
            let items = workspaceItems(w.id, d)
            let open = d.questions.filter { $0.message.from == w.id && d.isOpen($0) }
            let tickets = d.tickets.filter { $0.workspace == w.id && $0.ticket != nil }.map { t -> TicketRow in
                let key = w.id + "|" + t.ticket!
                let tItems = ticketItems(w.id, t.ticket!, d, messages: byTicket[key] ?? [], ticket: .some(firstTicket[key]))
                return TicketRow(ticket: t, unread: read.unread(ReadState.ticketKey(w.id, t.ticket!), in: tItems))
            }
            let line: String, at: String?
            if let q = open.last { line = q.message.body.text; at = q.message.createdAt }
            else if let last = items.last(where: { if case .theirs = $0.kind { return true }; if case .mine = $0.kind { return true }; return false }) {
                switch last.kind { case .theirs(let t, _, _): line = t; case .mine(let t, _): line = t; default: line = "" }
                at = last.at
            } else { line = lastSeenText(w.lastSeen, online: w.online); at = nil }
            let unread = read.unread(ReadState.workspaceKey(w.id), in: items)
            return RoomRow(workspace: w, lastLine: line, lastAt: at.map { String($0.prefix(while: { $0 != "~" })) }, unread: unread, openQuestions: open.count, tickets: tickets)
        }.sorted { ($0.lastAt ?? "") > ($1.lastAt ?? "") }  // newest first (ORCH-3018)
    }

    // MARK: Search (client only, over what is loaded)

    /// `generalCutoff`: General's messages up to this time are archived; a hit there opens its day, as the running chat does
    /// not show it (`GeneralArchive.cutoff`).
    static func search(_ query: String, _ d: ChatData, rows: [RoomRow], generalCutoff: String? = nil) -> ChatSearchResult {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let words = SearchWords(query)
        guard !words.isEmpty else { return ChatSearchResult() }
        var r = ChatSearchResult()
        r.rooms = rows.filter { words.match($0.workspace.displayName) }
        r.chats = rows.flatMap(\.tickets).filter {
            // a chat deleted on this phone stays out until something newer arrives
            if let cut = d.erased[ReadState.ticketKey($0.ticket.workspace, $0.ticket.ticket ?? "")], $0.ticket.at <= cut { return false }
            return words.match(($0.ticket.key ?? "") + " " + $0.ticket.displayTitle) || ($0.ticket.ticket ?? "").lowercased() == q
        }
        r.chats.sort { $0.ticket.at > $1.ticket.at }   // newest first, across the workspaces
        r.chats += oldHits(words, id: q, d)
        let inputs = ConversationInputs(messages: d.messages), ix = d.erased.isEmpty ? nil : ConversationBuilder.index(inputs)
        lazy var days = (ix ?? ConversationBuilder.index(inputs)).receiptDay   // only when an archived text of this phone is found
        func general(_ m: PhoneMessage) -> ChatRoute {
            guard let generalCutoff, GeneralArchive.isOld(m.message.createdAt, generalCutoff) else { return .general(m.workspaceId) }
            var line = ConvItem(id: m.id, at: m.message.createdAt, side: .them)
            line.day = m.message.body.day ?? (m.fromPhone ? days[m.workspaceId + "|" + m.id]?.day : nil)   // the day the chat files it under
            return .generalDay(m.workspaceId, day: ChatDay.key(of: line))
        }
        for m in d.messages where m.message.body.update == nil || m.message.body.update?.kind == "result" {
            guard !(m.message.body.isSilentResult) else { continue }
            guard words.match(m.message.body.text) else { continue }
            if let ix, let id = ConversationBuilder.conversation(of: m, ix, inputs), let cut = d.erased[ReadState.key(id)], m.message.createdAt <= cut { continue }
            let who = (m.fromPhone ? "You" : m.workspaceName)
            let route: ChatRoute = m.message.ticket.map { .ticket(workspace: m.workspaceId, ticket: $0) } ?? general(m)
            r.messages.append(SearchHit(id: m.id, route: route, who: who, text: m.message.body.text, at: m.message.createdAt))
        }
        r.messages.sort { $0.at > $1.at }
        return r
    }

    static let oldHitsMax = 50
    /// Forgotten tickets by title or key, newest first.
    private static func oldHits(_ words: SearchWords, id q: String, _ d: ChatData) -> [TicketRow] {
        let known = Set(d.workspaces.map(\.id))
        return d.old.filter { words.match(($0.value.key ?? "") + " " + $0.value.title) || $0.key.hasSuffix("|" + q) }
            .sorted { ($0.value.at, $0.key) > ($1.value.at, $1.key) }.lazy
            .compactMap { $0.value.ticket(id: $0.key) }
            .filter { known.contains($0.workspace) && $0.at > (d.erased[ReadState.ticketKey($0.workspace, $0.ticket ?? "")] ?? "") }
            .prefix(oldHitsMax).map { TicketRow(ticket: $0, unread: 0) }
    }

    // MARK: Composer wording

    /// Only an active ticket needs a delivery hint.
    static func composerNote(workspaceName: String, running: Bool?, review: Bool = false, finished: Bool = false) -> String? {
        guard !review, !finished, running == true else { return nil }
        return "\(workspaceName) reads this after its current step"
    }

    /// Under a day heading the heading says the day, so the bubble says the time (ORCH-6572). Without one, `timeText`.
    static func bubbleTime(_ iso: String, underDayHeading: Bool, now: Date = Date()) -> String {
        guard underDayHeading else { return timeText(iso, now: now) }
        guard let d = SharedISO.iso.date(from: String(iso.prefix(while: { $0 != "~" }))) else { return "" }
        return ShellTime.clock(d)
    }

    /// Display time: "9:41" today, otherwise a short date.
    static func timeText(_ iso: String, now: Date = Date(), calendar: Calendar = .current) -> String {
        guard let d = SharedISO.iso.date(from: String(iso.prefix(while: { $0 != "~" }))) else { return "" }
        if calendar.isDate(d, inSameDayAs: now) { return SharedISO.formatter("HH:mm", localeId: "en_GB").string(from: d) }
        if calendar.isDate(d, inSameDayAs: calendar.date(byAdding: .day, value: -1, to: now) ?? now) { return "Yesterday" }
        return SharedISO.formatter("d MMM").string(from: d)
    }
}

/// Names in a ticket chat. A typed name (dashboard, "not signed in") is shown as typed but cleaned again on the phone.
enum ChatNames {
    static let maxLength = 60
    /// One line, control and invisible characters dropped, spaces collapsed, 1-60 characters; nil when nothing is left.
    static func clean(_ raw: String) -> String? {
        // Line breaks and other control characters become a space; invisible (format) characters go.
        var kept = String.UnicodeScalarView()
        for s in raw.unicodeScalars where s.properties.generalCategory != .format && !CharacterSet.illegalCharacters.contains(s) {
            let breaks = CharacterSet.controlCharacters.contains(s) || [.lineSeparator, .paragraphSeparator].contains(s.properties.generalCategory)
            kept.append(breaks ? " " : s)
        }
        let text = String(kept).split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard !text.isEmpty else { return nil }
        return text.count > maxLength ? String(text.prefix(maxLength)) : text
    }

    /// The line above an incoming bubble in a ticket chat: "Claude · Marketing", "Nina Weber · not signed in",
    /// or the workspace name for its helper's updates.
    static func caption(_ item: ConvItem, workspaceName: String, memberName: String? = nil) -> String {
        // Another workspace in the ticket chat (team chat step 2): "Helper · Sales".
        if item.senderWs != nil { return (item.sender ?? "Helper") + " · " + (memberName ?? "Workspace") }
        guard let sender = item.sender else { return workspaceName }
        return sender + " · " + (item.typedName ? "not signed in" : workspaceName)
    }

    /// A chat line from the computer without a stable id gets a phone-only id ("chat-…"): it cannot be replied to.
    static func isLocalId(_ id: String) -> Bool { id.hasPrefix("chat-") || ReviewRules.isTrace(id) }

    /// Show the name only on the first bubble of a run from the same sender (as in a group chat).
    static func showsCaption(at index: Int, in items: [ConvItem]) -> Bool {
        let item = items[index]
        guard item.side == .them, item.kind == .message else { return false }
        guard index > 0 else { return true }
        let prev = items[index - 1]
        return !(prev.side == .them && prev.kind == .message && prev.sender == item.sender && prev.typedName == item.typedName
                 && prev.senderWs == item.senderWs)
    }
}
