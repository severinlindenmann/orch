import Foundation
import os

// The phone as a messenger (v3): per workspace one General conversation plus topics (tickets). Pure builders over what the
// relay returned (workspaces, messages, updates, questions) and the Outbox; read state is phone-local. The one rule
// (contracts/relay-api.md "General vs topics"): a workspace text with `ticket` is that topic, otherwise General; a phone text
// with `ticket` is that topic, with `general: true` General, with neither a *new topic* that is "Starting topic…" until a
// workspace ack with `reply_to` = its id names the ticket.

enum ConversationID: Hashable, Sendable {
    case general(workspace: String)
    case topic(workspace: String, ticket: String)
    /// A new topic the workspace has not acked yet. `id` = the text's client_id (stable while it is queued, sent and listed).
    case starting(workspace: String, id: String)

    var workspace: String {
        switch self { case .general(let w), .topic(let w, _), .starting(let w, _): w }
    }
    var ticket: String? { if case .topic(_, let t) = self { t } else { nil } }
    /// Where a message written here goes. A "starting" conversation has no composer target (nothing can be added to it yet).
    var target: SendTarget? {
        switch self {
        case .general(let w): .general(workspace: w)
        case .topic(let w, let t): .topic(workspace: w, ticket: t)
        case .starting: nil
        }
    }
}

enum TopicStatus: String, Sendable, CaseIterable {
    case working, waitingOnYou, review, waiting, paused, backlog, done, dropped, stopped, didntWork
    /// Short word: group headers and the info summary.
    var label: String {
        switch self {
        case .working: "Working"; case .waitingOnYou: "Needs your OK"; case .review: "Ready for review"; case .waiting: "Waiting"; case .paused: "Paused"; case .backlog: "Not started"
        case .done: "Done"; case .dropped: "Dropped"; case .stopped: "Stopped"; case .didntWork: "Didn't work"
        }
    }
    /// The chip words of the status workflow (PLAN-A section 5).
    var chip: String {
        switch self {
        case .working: "Helper is working"; case .waitingOnYou: "Needs your OK"; case .review: "Ready for review"; case .waiting: "Waiting"; case .paused: "Paused"; case .backlog: "Not started"
        case .done: "Done"; case .dropped: "Dropped"; case .stopped: "Stopped"; case .didntWork: "Didn't work"
        }
    }
    init(_ t: Ticket) {
        switch t.status {
        case .needsYou: self = .waitingOnYou
        case .working: self = .working
        case .review: self = .review
        case .waiting: self = .waiting
        case .paused: self = .paused
        case .backlog: self = .backlog
        case .done: self = t.view?.status == "dropped" ? .dropped : t.kind == "failure" ? .didntWork : (t.kind == "stopped" ? .stopped : .done)
        }
    }
}

/// Ticks under a message of this phone.
enum Receipt: Equatable, Sendable {
    case queued               // clock: still on the phone
    case sent                 // ✓ the relay stored it
    case delivered            // ✓✓ the workspace has it (delivered_at)
    case started              // ✓✓ + "Started": an ack/working update names it (reply_to); in General only "working": the helper has it
    case read                 // ✓✓ General: a helper read it, and is not on it any more (ORCH-6216)
    case failed(String)       // "Not sent" + NotSentNote's safe recovery sentence (never the relay's text); Try again / Discard
    var ticks: Int {
        switch self { case .queued, .failed: 0; case .sent: 1; case .delivered, .started, .read: 2 }
    }
}

struct ConvItem: Identifiable, Equatable, Sendable {
    enum Side: Sendable { case me, them }
    /// `accepted`: this phone's Accept of a result, one quiet line and no bubble (ORCH-6358).
    enum Kind: Sendable { case message, question, command, request, accepted }
    let id: String
    /// ISO time; sorts the conversation. Queued items use their creation time.
    let at: String
    let side: Side
    var by: String? = nil
    /// Who wrote it (a helper's name, or a name typed on the dashboard); the ticket chat shows it above an incoming bubble
    /// with the workspace ("Claude · Marketing") or "not signed in". nil = the workspace's helper.
    var sender: String? = nil
    /// The sender is a name typed on the dashboard: shown with "not signed in".
    var typedName: Bool = false
    /// Team chat step 2: a message another workspace in the ticket chat wrote (the host's copy names it in
    /// `origin.from`). The ticket chat shows that workspace's name and mark instead of the ticket's workspace.
    var senderWs: String? = nil
    /// The original message id of a group copy (`origin.id`): the same message as a ticket chat line with that id.
    var originId: String? = nil
    var day: String? = nil
    var kind: Kind = .message
    var text: String = ""
    var attachments: [MessageAttachment] = []
    var voice: VoiceMemo? = nil
    var location: LocationShare? = nil
    var feedback: Feedback? = nil
    /// RESULT / DID NOT WORK / STOPPED for update texts.
    var label: String? = nil
    /// Workspace text worth hearing: the speaker button (Speech.swift) uses `id` and `speak.lang`.
    var speak: SpeakHint? = nil
    /// Show the play button: `speak` set and the setting is not `never`, or the setting is `always`.
    var canPlay: Bool = false
    var replyTo: String? = nil
    /// The helper's first ticket chat line after the person's own: an answer to it, so it counts as unread.
    var answersMe: Bool = false
    var receipt: Receipt? = nil
    /// The newest text of this phone in General: its state is written out next to the ticks.
    var receiptWord = false
    /// With receipt .started: when the workspace last acked or picked up this text (the General "is working…" line times out from here).
    var workingSince: String? = nil
    /// Phone texts: the client_id (also the id of an outbox item).
    var clientId: String? = nil
    var question: Question? = nil
    /// A command card (orch.msg/2, ORCH-2600): "Management wants to start a ticket here".
    var command: CommandCard? = nil
    /// A request to the person from the feed (§12): "Plan ready. Start work?" with its options.
    var request: RequestCard? = nil
    /// The answer this phone (or someone else) gave to `question`; nil = open.
    var answer: String? = nil
    /// Files still on the phone (queued uploads): show them from disk.
    var queuedFiles: [PendingFile] = []
    /// A voice memo of this phone whose words are still being written down (ORCH-3434): the bubble says so.
    var writingDown = false
    /// The helper still writes this answer (ORCH-7021): "Writing…" stands where the time will.
    var writing = false
    /// What a RESULT update delivered (page, picture, file, pull request): tappable cards in the bubble.
    var artifacts: [TicketSnapshot.Attachment] = []
    /// This phone's General text: where it went and why (ORCH-3430, the workspace's newest `sorted` line about it).
    var sorted: SortedLine? = nil
    /// When the workspace sent `sorted` (a Move waits for a newer one).
    var sortedAt: String? = nil
    /// General feed notes without a host sequence are display-only (§12.11).
    var unreadEligible: Bool = true
    var seq: Int? = nil
    var incoming: Bool { side == .them }
    /// Keep the same SwiftUI row while an outbox copy becomes a listed message.
    /// `id` remains the server id for replies and other message actions.
    var rowID: String { clientId ?? id }

    /// One line for lists: the text, else what it carries.
    var preview: String {
        if kind == .question { return question?.message.body.text ?? text }
        if !text.isEmpty { return text }
        if let v = voice, !v.transcript.isEmpty { return v.transcript }
        if voice != nil || attachments.contains(where: { $0.kind == .voice }) { return "Voice message" }
        if let f = (attachments.first ?? nil) { return f.kind == .image ? "Photo" : f.name }
        if !queuedFiles.isEmpty { return queuedFiles[0].kind == .image ? "Photo" : (queuedFiles[0].kind == .voice ? "Voice message" : queuedFiles[0].name) }
        if location != nil { return "Location" }
        if feedback != nil { return "Feedback" }
        return ""
    }
}

struct TopicSummary: Identifiable, Equatable, Sendable {
    let id: ConversationID
    let title: String
    let key: String?
    let status: TopicStatus
    let lastLine: String
    let lastAt: String?
    let unread: Int
    /// "Starting topic…": a new topic the workspace has not acked yet.
    let isStarting: Bool
    let ticket: Ticket?
}

struct ConversationSummary: Equatable, Sendable {
    let id: ConversationID
    let lastLine: String
    let lastAt: String?
    let unread: Int
}

struct WorkspaceSummary: Identifiable, Equatable, Sendable {
    let workspace: Workspace
    let presence: Presence
    let general: ConversationSummary
    let topics: [TopicSummary]
    let openQuestions: Int
    /// Newest activity in General or any topic. Stored (ORCH-3434): the list sorts and previews by it on every draw,
    /// and building it from 200 topics per call was O(topics²) per row.
    let lastAt: String?
    init(workspace: Workspace, presence: Presence, general: ConversationSummary, topics: [TopicSummary], openQuestions: Int) {
        self.workspace = workspace; self.presence = presence; self.general = general; self.topics = topics
        self.openQuestions = openQuestions
        lastAt = ([general.lastAt] + topics.map(\.lastAt)).compactMap { $0 }.max()
    }
    /// The same summary with the presence of `now` (presence moves with the clock; nothing else here does).
    func at(_ presence: Presence) -> WorkspaceSummary {
        presence == self.presence ? self
            : WorkspaceSummary(workspace: workspace, presence: presence, general: general, topics: topics, openQuestions: openQuestions)
    }
    var id: String { workspace.id }
    var unread: Int { general.unread + topics.reduce(0) { $0 + $1.unread } }
    var isMuted: Bool { workspace.isMuted() }
    var lastLine: String { (topics.filter { $0.lastAt != nil && $0.lastAt == lastAt }.first?.lastLine) ?? general.lastLine }
}

struct ConversationInputs: Sendable {
    var workspaces: [Workspace] = []
    var messages: [PhoneMessage] = []
    var tickets: [Ticket] = []
    /// Every question seen, answered or not.
    var questions: [Question] = []
    var answers: [String: String] = [:]
    /// What this phone answered to results (question or request id -> words and time, ORCH-6358).
    var ownReviews: [String: OwnReview] = [:]
    var outbox: [OutboxItem] = []
    var speak: PhoneSettings.Speak = .auto
    var now: Date = Date()
    /// Phone-local "Delete": chat key -> messages up to this time are hidden (ArchiveStore).
    var erased: [String: String] = [:]
    /// Command cards from the v2 items (V2Fold), each shown in the chat V2Place names.
    var commands: [CommandCard] = []
    /// Requests and notes a workspace sent to its person through the feed (§12.1).
    var requests: [RequestCard] = []
    var notes: [V2Message] = []
    /// News not seen yet by chat key, from the relay (ORCH-5921): the ticket stays unread until it was seen.
    var news: [String: Int] = [:]
    /// "<workspace>|<ticket>" of every Space's chat (ORCH-4228): it is in its Space, never a row among the chats.
    var spaceChats: Set<String> = []
}

extension ReadState {
    func unread(_ chat: String, in items: [ConvItem]) -> Int {
        items.filter(unreadTest(chat)).count
    }
    /// Is this message of the chat unread, by the marks as they are now?
    func unreadTest(_ chat: String) -> (ConvItem) -> Bool {
        let s = seen[chat] ?? "", topic = chat.hasPrefix("t:"), sequence = sequenceRead(chat)
        return {
            let unread = !topic && $0.seq != nil ? $0.seq! > sequence : $0.at > s
            return $0.incoming && $0.question?.isMakeTicket != true && unread && Self.counts($0, topic: topic)
        }
    }
    /// Keep sequence marks in the existing persisted read state, alongside legacy timestamp marks.
    func sequenceRead(_ chat: String) -> Int { Int(seen["seq:" + chat] ?? "") ?? 0 }
    mutating func markSequenceRead(_ chat: String, upTo: Int) {
        guard upTo > sequenceRead(chat) else { return }
        var marks = seen
        marks["seq:" + chat] = String(upTo)
        self = ReadState(seen: marks)
    }
    /// What counts as unread (ORCH-3018, the same as the dashboard since ORCH-2440): in a ticket chat, a helper's own
    /// progress line does not; a question, request or command, a result (RESULT / DID NOT WORK / STOPPED), an answer to
    /// your message, a person's line and another workspace's line do. General counts every incoming message.
    static func counts(_ item: ConvItem, topic: Bool) -> Bool {
        guard item.unreadEligible else { return false }
        guard topic, item.kind == .message else { return true }
        return item.label != nil || item.replyTo != nil || item.answersMe || item.typedName || item.senderWs != nil
    }
    static func generalKey(_ ws: String) -> String { "g:" + ws }
    static func key(_ id: ConversationID) -> String {
        switch id {
        case .general(let w): generalKey(w)
        case .topic(let w, let t): ticketKey(w, t)
        case .starting(let w, let c): "s:\(w)|\(c)"
        }
    }
}

enum ConversationBuilder {
    struct Index {
        var ticketOfPhoneText: [String: String] = [:]     // phone text id -> ticket named by an ack
        /// phone text id -> its placeholder key (client id), for the extra takes that name it (`body.join`, ORCH-3546)
        var keyOfPhoneText: [String: String] = [:]
        /// phone text id -> time of its latest ack / working reply ("Working" receipt)
        var startedAt: [String: String] = [:]
        /// phone text id -> time of its latest working reply alone: a helper has read it (General, ORCH-6216)
        var workingAt: [String: String] = [:]
        /// phone text ids a workspace text answers
        var answered = Set<String>()
        /// "<workspace>|<ticket>" -> time of the latest message that says no agent works on it now: a result, failure or
        /// stopped update, or a snapshot with running false. A "Working" receipt older than that is over (owner 8 Nov, IMG_6624).
        var endedAt: [String: String] = [:]
        /// "<workspace>|<phone text id>" -> the day of its latest receipt that carries one (General chat bubbles), so a
        /// bubble needs no scan of every message.
        var receiptDay: [String: (at: String, day: String)] = [:]
        /// "<workspace>|<phone text id>" -> the workspace's newest "Sorted for you" line about it (ORCH-3430).
        var sorted: [String: (at: String, line: SortedLine)] = [:]
        /// phone text ids the workspace answered with "not accepted" (ORCH-6737): no topic starts from them
        var refused = Set<String>()
    }

    /// Everything one conversation draws from, sorted into conversations in one pass over the inputs (ORCH-3276): the
    /// workspace list builds every topic, and scanning all messages once per topic froze the phone with many workspaces.
    struct Prepared {
        var ix = Index()
        var known = Set<String>()
        /// Messages per conversation, in input order; a phone text that started a topic is also in that topic.
        var messages: [ConversationID: [PhoneMessage]] = [:]
        /// workspace -> client ids of its listed (not silent) messages: a queued text that is listed is not shown twice.
        var listed: [String: Set<String>] = [:]
        var outbox: [ConversationID: [OutboxItem]] = [:]
        var questions: [ConversationID: [Question]] = [:]
        /// The review rounds of a ticket: never a card in the chat, only what this phone answered (ReviewRules.trace).
        var reviews: [ConversationID: [Question]] = [:]
        /// "<workspace>|<ticket>" -> the first ticket with that key.
        var tickets: [String: Ticket] = [:]
        var commands: [ConversationID: [CommandCard]] = [:]
        var requests: [ConversationID: [RequestCard]] = [:]
        var notes: [ConversationID: [V2Message]] = [:]
        /// workspace -> its phone texts (for the topics that are still starting).
        var phoneTexts: [String: [PhoneMessage]] = [:]
        /// workspace -> its tickets with an id, in input order (one pass instead of a scan of all tickets per workspace).
        var workspaceTickets: [String: [Ticket]] = [:]

        func ticket(_ ws: String, _ t: String) -> Ticket? { tickets[ws + "|" + t] }
    }

    static func prepare(_ d: ConversationInputs) -> Prepared {
        let sp = PerfSignpost.begin("ConversationBuilder.prepare"); defer { PerfSignpost.end(sp) }
        var p = Prepared()
        p.ix = index(d)
        p.known = Set(d.workspaces.map(\.id))
        for pm in d.messages {
            if pm.fromPhone { p.phoneTexts[pm.workspaceId, default: []].append(pm) }
            guard !(pm.message.body.isSilentResult) else { continue }
            if let c = pm.clientId ?? pm.message.body.clientId { p.listed[pm.workspaceId, default: []].insert(c) }
            let own = conversation(of: pm, p.ix, d)
            if let own { p.messages[own, default: []].append(pm) }
            // General text that started a topic: shown first in that topic too
            if pm.fromPhone, pm.message.ticket == nil, let t = p.ix.ticketOfPhoneText[pm.id] {
                let topic = ConversationID.topic(workspace: pm.workspaceId, ticket: t)
                if own != topic { p.messages[topic, default: []].append(pm) }
            }
        }
        for o in d.outbox where o.kind == .send { p.outbox[outboxConversation(o), default: []].append(o) }
        for q in d.questions {
            let w = q.message.from
            if q.isReview {
                if let t = q.message.ticket { p.reviews[.topic(workspace: w, ticket: t), default: []].append(q) }
                continue
            }
            let id: ConversationID = q.message.ticket.map { .topic(workspace: w, ticket: $0) } ?? .general(workspace: w)
            p.questions[id, default: []].append(q)
        }
        for t in d.tickets {
            guard let id = t.ticket else { continue }
            if p.tickets[t.workspace + "|" + id] == nil { p.tickets[t.workspace + "|" + id] = t }
            p.workspaceTickets[t.workspace, default: []].append(t)
        }
        for c in d.commands where !c.isStop { p.commands[V2Place.conversation(c, workspaces: p.known), default: []].append(c) }
        for r in d.requests { p.requests[V2Place.conversation(r.message, workspaces: p.known), default: []].append(r) }
        for n in d.notes where !n.isQuietUpdate { p.notes[V2Place.conversation(n, workspaces: p.known), default: []].append(n) }
        return p
    }

    /// The start of the reply to a text the workspace did not accept (orch onesend.NOT_ACCEPTED).
    private static let notAccepted = "The workspace did not accept it"

    private static func isReceipt(_ m: TextMessage) -> Bool {
        guard let k = m.body.update?.kind else { return false }
        return k == "ack" || k == "working"
    }

    static func index(_ d: ConversationInputs) -> Index {
        var ix = Index()
        for pm in d.messages where pm.fromPhone && pm.message.ticket == nil && pm.message.body.join != true { ix.keyOfPhoneText[pm.id] = pendingKey(pm) }
        for pm in d.messages where !pm.fromPhone {
            let m = pm.message
            if m.body.isSorting {   // a malformed line is ignored, never indexed as a receipt
                if let line = m.body.sorted, let r = m.replyTo {
                    let k = pm.workspaceId + "|" + r
                    if ix.sorted[k].map({ m.createdAt > $0.at }) ?? true { ix.sorted[k] = (m.createdAt, line) }
                }
                continue
            }
            if let t = m.ticket, ends(m) {
                let k = "\(pm.workspaceId)|\(t)"
                if m.createdAt > (ix.endedAt[k] ?? "") { ix.endedAt[k] = m.createdAt }
            }
            if m.ticket == nil, m.body.update == nil, let r = m.replyTo, m.body.text.hasPrefix(notAccepted) { ix.refused.insert(r) }
            if m.body.update == nil, !m.body.isSilentResult, let r = m.replyTo { ix.answered.insert(r) }
            guard isReceipt(m), let r = m.replyTo else { continue }
            if m.body.update?.kind == "working", m.createdAt > (ix.workingAt[r] ?? "") { ix.workingAt[r] = m.createdAt }
            if let day = m.body.day {
                let k = pm.workspaceId + "|" + r
                if ix.receiptDay[k].map({ m.createdAt > $0.at }) ?? true { ix.receiptDay[k] = (m.createdAt, day) }   // ties: the first one, like max(by:)
            }
            if m.createdAt > (ix.startedAt[r] ?? "") { ix.startedAt[r] = m.createdAt }
            if let t = m.ticket, m.body.update?.kind == "ack" { ix.ticketOfPhoneText[r] = t }
        }
        // the same receipts from the feed (ORCH-3999): they mark the phone text started, they never show as a bubble
        for n in d.notes where n.isQuietUpdate {
            guard let r = n.replyTo, let k = n.updateKind, k == "ack" || k == "working" else { continue }
            if n.createdAt > (ix.startedAt[r] ?? "") { ix.startedAt[r] = n.createdAt }
            if k == "working", n.createdAt > (ix.workingAt[r] ?? "") { ix.workingAt[r] = n.createdAt }
            if k == "ack", let t = n.ticketId, ix.ticketOfPhoneText[r] == nil { ix.ticketOfPhoneText[r] = t }
        }
        // a question on the ticket: the work waits for the owner ("Needs you"), so the text is no longer "Working"
        for q in d.questions {
            guard let t = q.message.ticket else { continue }
            let k = "\(q.message.from)|\(t)"
            if q.message.createdAt > (ix.endedAt[k] ?? "") { ix.endedAt[k] = q.message.createdAt }
        }
        return ix
    }

    /// A workspace message that says no agent works on its ticket now: a result, failure, stopped or question update, or a
    /// snapshot without a run or waiting for the owner.
    static func ends(_ m: TextMessage) -> Bool {
        if let k = m.body.update?.kind, ["result", "failure", "stopped", "question"].contains(k) { return true }
        return m.body.ticketView?.running == false || m.body.ticketView?.status == "waiting"
    }

    /// The "Working" receipt of this phone text: acked or picked up, and nothing on its ticket said the work stopped since.
    static func isWorking(_ pm: PhoneMessage, _ ix: Index) -> Bool {
        guard let at = ix.startedAt[pm.id] else { return false }
        guard let t = pm.message.ticket ?? ix.ticketOfPhoneText[pm.id], let end = ix.endedAt["\(pm.workspaceId)|\(t)"] else { return true }
        return at > end
    }

    private static func pendingKey(_ pm: PhoneMessage) -> String { pm.clientId ?? pm.message.body.clientId ?? pm.id }

    /// The conversation a stored message belongs to; nil for a receipt (shown as ticks, not as a bubble).
    static func conversation(of pm: PhoneMessage, _ ix: Index? = nil, _ d: ConversationInputs) -> ConversationID? {
        guard !(pm.message.body.isSilentResult) else { return nil }
        let ix = ix ?? index(d)
        let m = pm.message, ws = pm.workspaceId
        if pm.fromPhone {
            if let t = m.ticket { return .topic(workspace: ws, ticket: t) }
            if ix.refused.contains(pm.id) { return .general(workspace: ws) }   // next to the reason, never "Starting topic…"
            if m.body.general == true { return .general(workspace: ws) }   // stays in General; the topic it started also shows it first (items)
            if let t = ix.ticketOfPhoneText[pm.id] { return .topic(workspace: ws, ticket: t) }
            // ORCH-3546: an extra take sent before the ack belongs to the new topic it names, never a second one
            if m.body.join == true, let r = m.replyTo {
                if let t = ix.ticketOfPhoneText[r] { return .topic(workspace: ws, ticket: t) }
                if let k = ix.keyOfPhoneText[r] { return .starting(workspace: ws, id: k) }
            }
            return .starting(workspace: ws, id: pendingKey(pm))
        }
        // Team chat step 2: a quiet group copy of a message in the ticket's group (members' talk) belongs in the ticket chat.
        if let t = m.ticket, isGroupTalk(pm, ticket: t) { return .topic(workspace: ws, ticket: t) }
        // what the group did (somebody joined, a task moved) has no words of its own: only the group shows it
        if m.body.group != nil, m.body.text.isEmpty, m.body.sharedFiles?.isEmpty != false { return nil }
        if let k = m.body.update?.kind, !["result", "failure", "stopped"].contains(k) { return nil }   // ack, working, note, question
        if let t = m.ticket { return .topic(workspace: ws, ticket: t) }
        if m.body.general != true, let r = m.replyTo, let t = ix.ticketOfPhoneText[r] { return .topic(workspace: ws, ticket: t) }
        return .general(workspace: ws)
    }

    /// A copy of a group text the ticket's workspace sent the phones (not an event, not a task card, not an own-seq stub).
    static func isGroupTalk(_ pm: PhoneMessage, ticket: String) -> Bool {
        let b = pm.message.body
        guard !pm.fromPhone, let g = b.group, g.host == pm.workspaceId, g.id == TeamChatRules.groupId(ticket: ticket),
              b.groupEvent == nil, b.task == nil, b.echoOf == nil, !b.text.isEmpty else { return false }
        return b.update?.kind == nil || b.update?.kind == "note"
    }

    private static func receipt(_ pm: PhoneMessage, _ ix: Index) -> Receipt {
        // General (ORCH-6216): "Got it" comes from the computer, before any helper runs, so it means delivered. Only
        // "working" (a helper took the text) or an answer to it means read.
        if pm.message.body.general == true, pm.message.ticket == nil {
            if ix.workingAt[pm.id] != nil { return ix.answered.contains(pm.id) ? .read : .started }
            if ix.answered.contains(pm.id), !ix.refused.contains(pm.id) { return .read }
            return pm.deliveredAt != nil || ix.startedAt[pm.id] != nil ? .delivered : .sent
        }
        if isWorking(pm, ix) { return .started }
        if ix.startedAt[pm.id] != nil { return .delivered }   // picked up, and the work on it has ended since
        return pm.deliveredAt != nil ? .delivered : .sent
    }

    private static func label(_ kind: String?) -> String? { ChatBuilder.label(forKind: kind) }

    private static func bubble(_ pm: PhoneMessage, _ ix: Index, _ d: ConversationInputs, chat: Bool = false) -> ConvItem {
        let m = pm.message, b = m.body
        // General, and a line of this ticket's group: what the person typed on the dashboard is theirs, never the workspace's
        let theirs = chat || (!pm.fromPhone && b.group?.host == pm.workspaceId)
        var item = ConvItem(id: pm.id, at: m.createdAt, side: theirs ? ChatDay.side(by: b.by, via: b.via, fromPhone: pm.fromPhone) : (pm.fromPhone ? .me : .them), text: b.text, attachments: b.attachments, voice: b.voice,
                            location: b.location, feedback: b.feedback)
        if chat {
            item.by = b.by; item.day = b.day
            if pm.fromPhone, item.day == nil { item.day = ix.receiptDay[pm.workspaceId + "|" + pm.id]?.day }
        }
        item.label = label(b.update?.kind); item.speak = b.speak; item.replyTo = m.replyTo
        // A group copy of another member's message: the host vouches only that the member wrote it (origin.from).
        if !pm.fromPhone, b.group?.host == pm.workspaceId, let from = b.origin?.from, from.hasPrefix("ws_"), from != pm.workspaceId {
            item.senderWs = from
        }
        item.originId = b.origin?.id
        if !pm.fromPhone, let shared = b.sharedFiles, b.group?.host == pm.workspaceId {   // the files of a group's line open here too
            item.artifacts = (b.ticketView?.attachments ?? []).filter { shared.contains($0.blobId ?? "") }
        }
        if !pm.fromPhone, !chat, item.side == .me { item.receipt = .delivered }
        if !pm.fromPhone, b.update?.kind == "result" { item.artifacts = b.ticketView?.attachments ?? [] }
        if !pm.fromPhone { item.canPlay = d.speak == .always || (b.speak != nil && d.speak != .never) }
        if pm.fromPhone {
            if let s = ix.sorted[pm.workspaceId + "|" + pm.id] { item.sorted = s.line; item.sortedAt = s.at }
            item.receipt = receipt(pm, ix); item.clientId = pendingKey(pm)
            if item.receipt == .started { item.workingSince = chat ? ix.workingAt[pm.id] : ix.startedAt[pm.id] }
        }
        return item
    }

    private static func queuedBubble(_ o: OutboxItem) -> ConvItem {
        var item = ConvItem(id: "q-" + o.clientId, at: o.createdAt, side: .me, text: o.text ?? "", attachments: [], voice: nil, location: o.location, feedback: nil)
        item.clientId = o.clientId; item.replyTo = o.replyTo
        item.queuedFiles = o.files + (o.voice.map { [$0.file] } ?? [])
        if let v = o.voice { item.voice = VoiceMemo(blobId: v.file.blobId ?? "", transcript: v.transcript, lang: v.lang, langSource: v.langSource) }
        item.writingDown = o.isWritingDown
        if let f = o.feedback { item.feedback = Feedback(artifactId: f.artifactId, artifactRev: f.artifactRev, verdict: f.verdict) }
        item.receipt = o.failure != nil ? .failed(NotSentNote.text(for: o)) : (o.sentMessageId != nil ? .sent : .queued)
        return item
    }

    private static func outboxConversation(_ o: OutboxItem) -> ConversationID {
        if let t = o.ticket { return .topic(workspace: o.workspace, ticket: t) }
        if !o.general, let first = o.joinAfter { return .starting(workspace: o.workspace, id: first) }   // in its first message's topic
        return o.general ? .general(workspace: o.workspace) : .starting(workspace: o.workspace, id: o.clientId)
    }

    /// Resolves a "starting" conversation once an ack named its ticket; any other id is returned unchanged.
    static func resolve(_ id: ConversationID, _ d: ConversationInputs) -> ConversationID {
        guard case .starting(let ws, let key) = id else { return id }
        let ix = index(d)
        if let pm = d.messages.first(where: { $0.fromPhone && $0.workspaceId == ws && pendingKey($0) == key }),
           case .topic(let w, let t)? = conversation(of: pm, ix, d) { return .topic(workspace: w, ticket: t) }
        return id
    }

    // MARK: One conversation

    static func items(_ id: ConversationID, _ d: ConversationInputs) -> [ConvItem] { items(id, d, prepare(d)) }

    /// One conversation from the prepared inputs: only its own messages, cards and lines are read.
    static func items(_ id: ConversationID, _ d: ConversationInputs, _ p: Prepared) -> [ConvItem] {
        let sp = PerfSignpost.begin("ConversationBuilder.items"); defer { PerfSignpost.end(sp) }
        let ix = p.ix
        var out: [ConvItem] = []
        let chat: Bool = if case .general = id { true } else { false }
        for pm in (p.messages[id] ?? []).reversed() { out.append(bubble(pm, ix, d, chat: chat)) }   // the list is newest first
        let listed = p.listed[id.workspace] ?? []
        for o in p.outbox[id] ?? [] where !listed.contains(o.clientId) {
            out.append(queuedBubble(o))
        }
        let rounds = p.reviews[id] ?? []
        for q in rounds {
            // the workspace has it once the ticket left this round
            let here = !rounds.contains { $0.message.createdAt > q.message.createdAt } && id.ticket.flatMap { p.ticket(id.workspace, $0) }.map { TopicStatus($0) == .review } == true
            if let own = ReviewRules.trace(q, own: d.ownReviews[q.id], outbox: d.outbox, waits: here) { out.append(own) }
        }
        for r in p.requests[id] ?? [] { if let own = ReviewRules.trace(r, own: d.ownReviews[r.id]) { out.append(own) } }
        let texts = out.count
        for q in p.questions[id] ?? [] {
            var item = ConvItem(id: q.id, at: q.message.createdAt, side: .them, kind: .question, text: q.message.body.text)
            item.question = q; item.answer = d.answers[q.id]
            out.append(item)
        }
        if case .topic(let ws, let t) = id { out += chatLines(p.ticket(ws, t), shown: out) }
        out = ReviewRules.withoutDoubles(out)
        for c in p.commands[id] ?? [] {
            var item = ConvItem(id: c.id, at: c.message.createdAt, side: .them, kind: .command, text: c.title)
            item.command = c
            out.append(item)
        }
        for r in p.requests[id] ?? [] {
            var item = ConvItem(id: r.id, at: r.message.createdAt, side: .them, kind: .request, text: r.title)
            item.request = r
            out.append(item)
        }
        for n in p.notes[id] ?? [] {
            let details = n.details.map { "\n\n" + $0 } ?? ""
            let writer = n.groupWriter
            var item = ConvItem(id: n.id, at: n.createdAt, side: writer == "you" ? .me : .them, text: n.summary + details)
            if writer == "you" { item.receipt = .delivered } else { item.senderWs = writer }
            if case .general = id { item.unreadEligible = n.seq != nil; item.seq = n.seq }
            out.append(item)
        }
        // Of the same second: the texts first, in the order they were written (ORCH-5844: their ids are random), the rest by id.
        out = out.enumerated().sorted { a, b in
            if a.element.at != b.element.at { return a.element.at < b.element.at }
            return min(a.offset, b.offset) < texts ? a.offset < b.offset : a.element.id < b.element.id
        }.map(\.element)
        if let cut = d.erased[ReadState.key(id)] { out.removeAll { $0.at <= cut } }
        if case .topic = id {
            let review = id.ticket.flatMap { p.ticket(id.workspace, $0) }.map { TopicStatus($0) == .review } ?? false
            return mergingResults(out, review: review)
        }
        return out
    }

    /// The ticket's chat lines (history `chat_message`, from the dashboard or a helper's chat answer) as bubbles with
    /// names, so the ticket chat shows the same messages as the computer. A line the phone already has as a relay
    /// message (same id; for an old line without an id, the same text from the same side) is shown once.
    static func chatLines(workspace ws: String, ticket: String, _ d: ConversationInputs, shown: [ConvItem]) -> [ConvItem] {
        chatLines(d.tickets.first(where: { $0.workspace == ws && $0.ticket == ticket }), shown: shown)
    }
    static func chatLines(_ ticket: Ticket?, shown: [ConvItem]) -> [ConvItem] {
        guard let t = ticket else { return [] }
        let ids = Set(shown.map(\.id) + shown.compactMap(\.originId))
        var out: [ConvItem] = []
        var asked = false   // the person wrote last: the helper's next line answers them (a ticket line names no reply)
        for line in t.view?.historyTail ?? [] where line.chat {
            guard let at = line.at, !line.text.isEmpty else { continue }
            let person = (line.role ?? "").lowercased() == "person"
            let side: ConvItem.Side = person && line.name == nil ? .me : .them
            let answers = asked && !person
            asked = side == .me || (asked && person)
            if let mid = line.messageId, ids.contains(mid) { continue }
            // An old line without an id: shown once when the phone already has the same text from the same side.
            if line.messageId == nil, shown.contains(where: { $0.side == side && $0.text == line.text }) { continue }
            var item = ConvItem(id: line.messageId ?? ("chat-" + line.id), at: at, side: side, text: line.text)
            if side == .them {
                if person { item.sender = line.name; item.typedName = true }
                else { item.sender = line.by.flatMap { $0.isEmpty ? nil : $0 } }
            }
            if side == .me { item.receipt = .delivered }
            item.answersMe = answers
            out.append(item)
        }
        return out
    }

    /// Combine only adjacent agent results after hidden updates have been removed.
    static func mergingResults(_ items: [ConvItem], review: Bool) -> [ConvItem] {
        var out: [ConvItem] = []
        var index = 0
        while index < items.count {
            var item = items[index]
            index += 1
            guard item.incoming, item.kind == .message, item.label == "RESULT" else {
                out.append(item); continue
            }
            while index < items.count, items[index].incoming, items[index].kind == .message, items[index].label == "RESULT" {
                item.attachments += items[index].attachments
                item.artifacts += items[index].artifacts
                index += 1
            }
            var seen = Set<String>()
            item.attachments = item.attachments.filter {
                seen.insert($0.blobId.isEmpty ? "name:" + $0.name : "blob:" + $0.blobId).inserted
            }
            item.artifacts = item.artifacts.filter {
                let key: String
                if let blob = $0.blobId, !blob.isEmpty { key = "blob:" + blob }
                else if let name = $0.name, !name.isEmpty { key = "name:" + name }
                else { key = "artifact:" + $0.id }
                return seen.insert(key).inserted
            }
            item.label = "Result"
            item.text = ConversationRules.withoutReviewHeadline(item.text)
            out.append(item)
        }
        return out
    }

    // MARK: Lists

    static func topics(workspace ws: String, _ d: ConversationInputs, read: ReadState) -> [TopicSummary] { topics(workspace: ws, d, read: read, prepare(d)) }
    static func topics(workspace ws: String, _ d: ConversationInputs, read: ReadState, _ p: Prepared) -> [TopicSummary] {
        var out: [TopicSummary] = []
        for t in p.workspaceTickets[ws] ?? [] where !d.spaceChats.contains(ws + "|" + t.ticket!) {
            let id = ConversationID.topic(workspace: ws, ticket: t.ticket!)
            let its = items(id, d, p)
            if its.isEmpty, d.erased[ReadState.key(id)] != nil { continue }   // deleted on this phone, nothing new since
            let last = its.last(where: { $0.kind == .message || $0.answer == nil })
            // Activity includes every item and the latest ticket update, independent of the preview selection.
            let lastAt = [its.last?.at, t.at].compactMap { $0 }.max()
            out.append(TopicSummary(id: id, title: t.displayTitle, key: t.key, status: TopicStatus(t), lastLine: last?.preview ?? t.text,
                                    lastAt: lastAt, unread: max(read.unread(ReadState.key(id), in: its), d.news[ReadState.key(id)] ?? 0), isStarting: false, ticket: t))
        }
        // New topics that are not acked yet (stored or still queued).
        let ix = p.ix
        var seen = Set<String>()
        for pm in p.phoneTexts[ws] ?? [] {
            guard case .starting(_, let key)? = conversation(of: pm, ix, d), seen.insert(key).inserted else { continue }   // one row per topic
            out.append(startingSummary(.starting(workspace: ws, id: key), text: bubble(pm, ix, d).preview, at: pm.message.createdAt))
        }
        for o in d.outbox where o.kind == .send && o.workspace == ws && o.isNewTopic && !seen.contains(o.clientId) {
            if p.listed[ws]?.contains(o.clientId) == true || d.messages.contains(where: { ($0.clientId ?? $0.message.body.clientId) == o.clientId }) { continue }
            out.append(startingSummary(.starting(workspace: ws, id: o.clientId), text: queuedBubble(o).preview, at: o.createdAt))
        }
        // Newest first, like a messenger (ORCH-3018): a chat waiting on you does not jump ahead; Needs your OK shows it.
        return out.enumerated().sorted { a, b in
            let la = a.element.lastAt ?? "", lb = b.element.lastAt ?? ""
            return la != lb ? la > lb : a.offset < b.offset
        }.map(\.element)
    }

    private static func startingSummary(_ id: ConversationID, text: String, at: String) -> TopicSummary {
        TopicSummary(id: id, title: text.isEmpty ? "New ticket" : String(text.prefix(60)), key: nil, status: .working, lastLine: "Getting started…", lastAt: at, unread: 0, isStarting: true, ticket: nil)
    }

    static func general(workspace ws: String, _ d: ConversationInputs, read: ReadState) -> ConversationSummary { general(workspace: ws, d, read: read, prepare(d)) }
    static func general(workspace ws: String, _ d: ConversationInputs, read: ReadState, _ p: Prepared) -> ConversationSummary {
        let id = ConversationID.general(workspace: ws), its = items(id, d, p)
        let last = its.last(where: { $0.kind == .message || $0.answer == nil })
        return ConversationSummary(id: id, lastLine: last?.preview ?? "", lastAt: its.last?.at, unread: read.unread(ReadState.key(id), in: its))
    }

    /// The workspace list: newest activity first (ORCH-3018; WorkspacesListRules.ordered keeps the same order).
    static func summaries(_ d: ConversationInputs, read: ReadState) -> [WorkspaceSummary] { summaries(d, read: read, prepare(d)) }
    static func summaries(_ d: ConversationInputs, read: ReadState, _ p: Prepared) -> [WorkspaceSummary] {
        let sp = PerfSignpost.begin("ConversationBuilder.summaries"); defer { PerfSignpost.end(sp) }
        return order(d.workspaces.map { summary(of: $0, d, read: read, p) })
    }
    /// One workspace's row of the list.
    static func summary(of w: Workspace, _ d: ConversationInputs, read: ReadState, _ p: Prepared) -> WorkspaceSummary {
        WorkspaceSummary(workspace: w, presence: w.presence(now: d.now), general: general(workspace: w.id, d, read: read, p),
                         topics: topics(workspace: w.id, d, read: read, p),
                         openQuestions: ChatsRowRules.openQuestions(d.questions, answers: d.answers, workspace: w.id).count
                             + p.requests.reduce(0) { n, place in place.key.workspace == w.id ? n + place.value.filter(\.needsOK).count : n })
    }
    static func order(_ summaries: [WorkspaceSummary]) -> [WorkspaceSummary] { summaries.sorted { ($0.lastAt ?? "") > ($1.lastAt ?? "") } }
}

/// Everything one workspace's summary is built from (ORCH-3434). While a workspace's key is unchanged its summary is
/// reused, so a new message rebuilds one workspace, not all of them. Pure: the inputs, split by workspace in one pass.
struct WorkspaceSummaryKey: Equatable {
    var workspace: Workspace
    var messages: [PhoneMessage] = []
    var tickets: [Ticket] = []
    var questions: [Question] = []
    var answers: [String: String] = [:]
    var outbox: [OutboxItem] = []
    /// Read marks and phone-local deletes whose chat key names this workspace.
    var read: [String: String] = [:]
    var erased: [String: String] = [:]
    /// Unseen news whose chat key names this workspace.
    var news: [String: Int] = [:]
    var commands: [CommandCard] = []
    var requests: [RequestCard] = []
    /// How many of `requests` still need the person's OK: one that expires changes the key by the clock alone.
    var needsOK = 0
    var notes: [V2Message] = []
    /// Shared by all: which workspaces are known (V2 placement) and the read-aloud setting.
    var known: [String] = []
    var speak: PhoneSettings.Speak = .auto

    static func all(_ d: ConversationInputs, read: ReadState) -> [String: WorkspaceSummaryKey] {
        let known = d.workspaces.map(\.id), knownSet = Set(known)
        var keys: [String: WorkspaceSummaryKey] = [:]
        for w in d.workspaces { keys[w.id] = WorkspaceSummaryKey(workspace: w, known: known, speak: d.speak) }
        for m in d.messages where keys[m.workspaceId] != nil { keys[m.workspaceId]!.messages.append(m) }
        for t in d.tickets where keys[t.workspace] != nil { keys[t.workspace]!.tickets.append(t) }
        for q in d.questions where keys[q.message.from] != nil {
            keys[q.message.from]!.questions.append(q)
            if let a = d.answers[q.id] { keys[q.message.from]!.answers[q.id] = a }
        }
        for o in d.outbox where keys[o.workspace] != nil { keys[o.workspace]!.outbox.append(o) }
        for c in d.commands { let ws = V2Place.conversation(c, workspaces: knownSet).workspace; keys[ws]?.commands.append(c) }
        for r in d.requests { let ws = V2Place.conversation(r.message, workspaces: knownSet).workspace; keys[ws]?.requests.append(r) }
        for (w, k) in keys { keys[w]!.needsOK = k.requests.filter(\.needsOK).count }
        for n in d.notes { let ws = V2Place.conversation(n, workspaces: knownSet).workspace; keys[ws]?.notes.append(n) }   // receipts too: they move the ticks
        for (k, v) in read.seen { if let w = workspace(ofChatKey: k) { keys[w]?.read[k] = v } }
        for (k, v) in d.erased { if let w = workspace(ofChatKey: k) { keys[w]?.erased[k] = v } }
        for (k, v) in d.news { if let w = workspace(ofChatKey: k) { keys[w]?.news[k] = v } }
        return keys
    }

    /// The same keys as `all`, built from slices kept across changes (ORCH-3460). Building and comparing `all` copied and
    /// walked every message of every workspace (~255 ms with 30 workspaces x 200 chats, also when nothing changed). Here an
    /// input list that did not change returns its old slices, and a slice equal to its old one keeps the old storage, so
    /// comparing an unchanged workspace's key is a pointer check per field (Array and Dictionary `==` test storage first).
    struct Memo {
        private var messages = SplitMemo<[PhoneMessage], [PhoneMessage]>()
        private var tickets = SplitMemo<[Ticket], [Ticket]>()
        private var commands = SplitMemo<Placed<CommandCard>, [CommandCard]>()
        private var requests = SplitMemo<Placed<RequestCard>, [RequestCard]>()
        private var notes = SplitMemo<Placed<V2Message>, [V2Message]>()
        private var read = SplitMemo<[String: String], [String: String]>()
        private var erased = SplitMemo<[String: String], [String: String]>()

        mutating func keys(_ d: ConversationInputs, read seen: ReadState) -> [String: WorkspaceSummaryKey] {
            let known = d.workspaces.map(\.id)
            var keys: [String: WorkspaceSummaryKey] = [:]
            for w in d.workspaces { keys[w.id] = WorkspaceSummaryKey(workspace: w, known: known, speak: d.speak) }
            for (w, s) in messages.slices(of: d.messages, split: { Self.group($0) { $0.workspaceId } }) { keys[w]?.messages = s }
            for (w, s) in tickets.slices(of: d.tickets, split: { Self.group($0) { $0.workspace } }) { keys[w]?.tickets = s }
            for q in d.questions where keys[q.message.from] != nil {
                keys[q.message.from]!.questions.append(q)
                if let a = d.answers[q.id] { keys[q.message.from]!.answers[q.id] = a }
            }
            for o in d.outbox where keys[o.workspace] != nil { keys[o.workspace]!.outbox.append(o) }
            for (w, s) in commands.slices(of: Placed(items: d.commands, known: known), split: { p in
                let set = Set(p.known); return Self.group(p.items) { V2Place.conversation($0, workspaces: set).workspace }
            }) { keys[w]?.commands = s }
            for (w, s) in requests.slices(of: Placed(items: d.requests, known: known), split: { p in
                let set = Set(p.known); return Self.group(p.items) { V2Place.conversation($0.message, workspaces: set).workspace }
            }) { keys[w]?.requests = s; keys[w]?.needsOK = s.filter(\.needsOK).count }
            for (w, s) in notes.slices(of: Placed(items: d.notes, known: known), split: { p in
                let set = Set(p.known); return Self.group(p.items) { V2Place.conversation($0, workspaces: set).workspace }
            }) { keys[w]?.notes = s }
            for (w, s) in read.slices(of: seen.seen, split: Self.groupChatKeys) { keys[w]?.read = s }
            for (w, s) in erased.slices(of: d.erased, split: Self.groupChatKeys) { keys[w]?.erased = s }
            for (k, v) in d.news { if let w = WorkspaceSummaryKey.workspace(ofChatKey: k) { keys[w]?.news[k] = v } }   // at most 200
            return keys
        }
        private static func group<E>(_ items: [E], by ws: (E) -> String) -> [String: [E]] {
            var out: [String: [E]] = [:]
            for e in items { out[ws(e), default: []].append(e) }
            return out
        }
        private static func groupChatKeys(_ d: [String: String]) -> [String: [String: String]] {
            var out: [String: [String: String]] = [:]
            for (k, v) in d { if let w = workspace(ofChatKey: k) { out[w, default: [:]][k] = v } }
            return out
        }
    }
    /// A v2 list and the workspaces its items are placed by: the placement changes when either does.
    struct Placed<T: Equatable>: Equatable { var items: [T]; var known: [String] }

    /// The workspace a read or delete key names: "ws:<ws>", "g:<ws>", "t:<ws>|<ticket>", "s:<ws>|<id>", "seq:g:<ws>".
    static func workspace(ofChatKey key: String) -> String? {
        var rest = Substring(key)
        if rest.hasPrefix("seq:") { rest = rest.dropFirst(4) }
        guard let colon = rest.firstIndex(of: ":") else { return nil }
        let after = rest[rest.index(after: colon)...]
        let ws = after.firstIndex(of: "|").map { after[..<$0] } ?? after
        return ws.isEmpty ? nil : String(ws)
    }
}

/// One input split by workspace, kept across changes (ORCH-3460): the same source returns the same slices, and after a
/// change a slice equal to its old one keeps the old storage, so a later `==` on it is a pointer check.
struct SplitMemo<Source: Equatable, Slice: Equatable> {
    private var source: Source?
    private var kept: [String: Slice] = [:]
    mutating func slices(of new: Source, split: (Source) -> [String: Slice]) -> [String: Slice] {
        if let source, source == new { return kept }
        var fresh = split(new)
        for (w, s) in fresh { if let old = kept[w], old == s { fresh[w] = old } }
        source = new; kept = fresh
        return fresh
    }
}

extension ConversationRules {
    /// Remove only the opening review headline and its line break, preserving a nonempty body verbatim.
    static func withoutReviewHeadline(_ text: String) -> String {
        guard let newline = text.firstIndex(where: { $0.isNewline }),
              text[..<newline].lowercased().hasPrefix("ready for your review") else { return text }
        let body = text[text.index(after: newline)...]
        return body.isEmpty ? text : String(body)
    }
}

// MARK: Voice language label

enum LanguageLabel {
    /// The language of a conversation: the most used language of its voice memos (ties: the newest), else `fallback` (device language).
    static func conversationLanguage(_ items: [ConvItem], fallback: String = Locale.current.language.languageCode?.identifier ?? "en") -> String {
        var counts: [String: (n: Int, last: Int)] = [:]
        for (i, it) in items.enumerated() { if let l = it.voice?.lang { let c = counts[l] ?? (0, 0); counts[l] = (c.n + 1, i) } }
        return counts.max { ($0.value.n, $0.value.last) < ($1.value.n, $1.value.last) }?.key ?? fallback
    }
    /// "DE-CH" etc. only when the memo's language differs from the conversation's, else nil (no label).
    static func label(memo: String, conversation: String) -> String? {
        memo.caseInsensitiveCompare(conversation) == .orderedSame ? nil : memo.uppercased()
    }
}

/// A value built from one input, built again only when the input changed (ORCH-3460). Unchanged Array and Dictionary
/// inputs compare by storage first, so a hit costs a few pointer checks; the same output keeps its storage too.
struct InputMemo<Input: Equatable, Output> {
    private let make: (Input) -> Output
    private var last: (input: Input, output: Output)?
    init(_ make: @escaping (Input) -> Output) { self.make = make }
    mutating func value(_ input: Input) -> Output {
        if let last, last.input == input { return last.output }
        let out = make(input)
        last = (input, out)
        return out
    }
    mutating func drop() { last = nil }
}
