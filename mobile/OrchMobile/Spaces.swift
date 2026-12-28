import Foundation

// Spaces on the phone (ORCH-4228, relay-api.md "Spaces on the phone"; owner pick A, 25 Dec): a workspace's open Spaces
// sit on top of its screen. A Space opens with two parts: Chat (its lead helper's own ticket chat, Load on open) and
// Needs you (the open questions of its tickets). Never a to-do, a note or a file: the relay has no field for them.

/// One open Space of a workspace (`spaces` of `GET /v1/phone/workspaces`).
struct WorkspaceSpace: Codable, Sendable, Equatable, Hashable, Identifiable {
    let id: String
    let name: String
    var icon: String? = nil
    var goal: String? = nil
    /// YYYY-MM-DD
    var ends: String? = nil
    var open = 0
    var done = 0
    var working = 0
    /// The ticket id of its chat.
    var chat: String? = nil

    /// One entry this phone cannot read never takes the others away.
    struct Lossy: Decodable {
        let space: WorkspaceSpace?
        init(from decoder: Decoder) throws { space = try? WorkspaceSpace(from: decoder) }
    }

    static func usable(_ list: [Lossy]) -> [WorkspaceSpace] {
        var seen = Set<String>()
        return list.compactMap(\.space).compactMap { s in
            guard let ref = SpaceQuestionRules.usable(SpaceRef(id: s.id, name: s.name)), seen.insert(s.id).inserted else { return nil }
            var chat = s.chat
            if let t = chat, !t.hasPrefix("t_") || t.contains("|") { chat = nil }
            return WorkspaceSpace(id: ref.id, name: ref.name, icon: s.icon, goal: s.goal, ends: s.ends,
                                  open: max(0, s.open), done: max(0, s.done), working: max(0, s.working), chat: chat)
        }
    }
}

/// The two parts of a Space.
enum SpacePart: Hashable { case chat, needs }

enum SpaceRules {
    static let tellLead = "Tell the lead helper what you need"
    static let nothingHere = "Nothing needs you here."
    static let notReachable = TicketStepWords.notReachable

    static func chatKeys(_ workspaces: [Workspace]) -> Set<String> {
        Set(workspaces.flatMap { w in (w.spaces ?? []).compactMap { s in s.chat.map { w.id + "|" + $0 } } })
    }

    enum Tone: Equatable { case muted, working, needsYou }
    /// The line under a Space's name in the list.
    static func status(waiting: Int, working: Int, reachable: Bool) -> (words: String, tone: Tone) {
        if !reachable { return (notReachable, .needsYou) }
        if waiting > 0 { return (SpaceQuestionRules.waiting(waiting), .needsYou) }
        return working > 0 ? (helpers(working), .working) : ("Nothing waits", .muted)
    }
    static func helpers(_ n: Int) -> String { n == 1 ? "1 helper working" : "\(n) helpers working" }

    /// "Ends 15 Jan", "9 open", "5 done", "3 helpers working": what is zero is left out.
    static func facts(_ s: WorkspaceSpace, now: Date = Date()) -> [String] {
        [s.ends.flatMap { day($0, now: now) }.map { "Ends " + $0 }, s.open > 0 ? "\(s.open) open" : nil,
         s.done > 0 ? "\(s.done) done" : nil, s.working > 0 ? helpers(s.working) : nil].compactMap { $0 }
    }
    /// "15 Jan", with the year when it is another one.
    static func day(_ iso: String, now: Date = Date()) -> String? {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian); f.locale = Locale(identifier: "en_US_POSIX"); f.isLenient = false
        f.dateFormat = "yyyy-MM-dd"
        guard let d = f.date(from: iso) else { return nil }
        f.locale = Locale(identifier: "en_GB")
        f.dateFormat = f.calendar.component(.year, from: d) == f.calendar.component(.year, from: now) ? "d MMM" : "d MMM yyyy"
        return f.string(from: d)
    }

    static func leadLine(working: Bool, reachable: Bool) -> String {
        reachable ? (working ? "Lead helper · working…" : "Lead helper") : notReachable
    }

    /// VoiceOver for a row: "Winter launch, 2 waiting, Winter tours bookable by 15 January".
    static func spoken(_ s: WorkspaceSpace, status: String) -> String {
        [s.name, status, s.goal ?? ""].filter { !$0.isEmpty }.joined(separator: ", ")
    }

    // MARK: the chat

    /// A question of one of the Space's tickets as it stands in that ticket's own chat.
    struct Asked: Equatable { let item: ConvItem; let isOpen: Bool }

    /// The Space's one chat: the lead's lines with the questions of its tickets as cards. An answered question stays where
    /// it was asked, as far back as the chat's lines go; one that closed another way is only its line.
    static func items(lines: [ConvItem], asked: [Asked]) -> [ConvItem] {
        let first = lines.first?.at
        let cards = asked.filter { a in
            a.isOpen || ((a.item.answer != nil || a.item.request?.state?.value == "answered") && first.map { a.item.at >= $0 } == true)
        }.map(\.item)
        let shown = lines.filter { line in !cards.contains { isReport(line, of: $0) } }.map(finished)
        return (shown + cards).enumerated().sorted { a, b in
            a.element.at != b.element.at ? a.element.at < b.element.at : a.offset < b.offset
        }.map(\.element)
    }

    private static func plain(_ text: String) -> String {
        text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
    /// The workspace's report line "FERN-37 Launch mail asks: Send it?" (spacelead.py) of a question shown as a card.
    static func isReport(_ line: ConvItem, of card: ConvItem) -> Bool {
        guard line.kind == .message, line.sender == "orch", let key = card.ticketKey, line.text.hasPrefix(key + " "),
              let asks = line.text.range(of: " asks: ") else { return false }
        var question = plain(card.request?.title ?? card.question?.message.body.text ?? "")
        while question.hasSuffix("…") { question.removeLast() }
        let start = question.prefix(80).trimmingCharacters(in: .whitespaces)
        return !start.isEmpty && plain(String(line.text[asks.upperBound...])).hasPrefix(start)
    }

    /// "FERN-36 Picture page is finished and in Review (4 of 4 steps done)." as a Finished note: which ticket, then what.
    static func finished(_ line: ConvItem) -> ConvItem {
        guard line.kind == .message, line.sender == "orch",
              let m = line.text.wholeMatch(of: #/([A-Z][A-Z0-9]{0,9}-[0-9]{1,9}) (.+) is (finished and in (?:Review|Done)(?: \([0-9]+ of [0-9]+ steps done\))?\.)/#)
        else { return line }
        var out = line
        out.label = "Finished"
        out.text = "\(m.1) · \(m.2)\nIt is \(m.3)"
        return out
    }
}

extension ConvItem {
    /// The Space, ticket and key of the question or request on this card.
    var space: SpaceRef? { question?.message.body.space ?? request?.space }
    var ticketId: String? { question?.message.ticket ?? request?.message.ticketId }
    var ticketKey: String? { question?.message.key ?? request?.message.ticketKey }
}

extension AppModel {
    func isSpaceChat(_ workspace: String, _ ticket: String?) -> Bool {
        ticket.map { spaceChats.contains(workspace + "|" + $0) } ?? false
    }
    func space(_ id: String, workspace: String) -> WorkspaceSpace? { self.workspace(workspace)?.spaces?.first { $0.id == id } }
    func space(chat ticket: String, workspace: String) -> WorkspaceSpace? { self.workspace(workspace)?.spaces?.first { $0.chat == ticket } }

    /// What waits for the person in one Space, marked as read or not: like a ticket, the Space keeps its open questions.
    func spaceHolds(_ id: String, workspace: String) -> [NeedsYouRules.Hold] {
        needsOpen.holds.filter { $0.conversation.workspace == workspace && $0.space?.id == id }
    }

    /// The Space's chat as the screen shows it.
    func spaceItems(_ space: WorkspaceSpace, workspace: String) -> [ConvItem] {
        let lines = space.chat.map { conversationItems(.topic(workspace: workspace, ticket: $0)) } ?? []
        var tickets = Set(chatData.questions.filter { $0.message.from == workspace && $0.message.body.space?.id == space.id }.compactMap(\.message.ticket))
        tickets.formUnion(v2.requests.values.filter { $0.owner == workspace && $0.space?.id == space.id }.compactMap(\.message.ticketId))
        if let chat = space.chat { tickets.remove(chat) }   // the lead's own questions are in its lines already
        let asked = tickets.flatMap { t -> [SpaceRules.Asked] in
            let items = conversationItems(.topic(workspace: workspace, ticket: t))
            return items.indices.filter { items[$0].space?.id == space.id && items[$0].question?.isMakeTicket != true && items[$0].request?.isReview != true }
                .map { SpaceRules.Asked(item: items[$0], isOpen: ConversationRules.isOpenQuestion(index: $0, in: items)) }
        }
        return SpaceRules.items(lines: lines, asked: asked.sorted { ($0.item.at, $0.item.id) < ($1.item.at, $1.item.id) })
    }
}
