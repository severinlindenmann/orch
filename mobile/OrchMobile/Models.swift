import Foundation

/// Wire models of the phone API (contracts/relay-api.md). Unknown fields are ignored.
struct ListResponse<T: Decodable & Sendable>: Decodable, Sendable {
    let items: [T]
    let next: String?
}

struct WorkspaceRef: Codable, Sendable, Equatable, Identifiable {
    let id: String
    let name: String
    var displayName: String { OrchMobile.displayName(name) }
}

struct PairResponse: Decodable, Sendable {
    let phoneId: String
    let token: String
    let workspaces: [WorkspaceRef]
}

/// Workspace names are shown exactly as the relay returns them.
func displayName(_ raw: String) -> String { raw.trimmingCharacters(in: .whitespacesAndNewlines) }

/// `{on, since, ends_at, machine}`: the computer keeps awake and sends every question to this phone.
struct MobileMode: Codable, Sendable, Equatable {
    let on: Bool
    var since: String? = nil
    var endsAt: String? = nil
    var machine: String? = nil
}

struct WorkspaceCan: Codable, Sendable, Equatable {
    var chat: Bool
    var tasks: Bool
    var files: Bool
}

struct Workspace: Codable, Sendable, Equatable, Identifiable {
    let id: String
    let name: String
    let description: String?
    let tags: [String]
    var online: Bool
    /// As the list said it at its last other change; what the phone knows now is `AppModel.lastSeen(of:)` (ORCH-4238).
    var lastSeen: String?
    let openQuestions: Int
    /// `null`, a UTC time, or "forever" (PATCH /v1/phone/workspaces/<id>).
    var mutedUntil: String? = nil
    /// Mobile mode of the workspace's computer (relay-api.md, Mobile mode); nil from an older relay.
    var mobileMode: MobileMode? = nil
    /// Look chosen in the workspace (contracts/look.md); nil = letter + Automatic colour. Unknown values fall back in `Look.shown`.
    var icon: String? = nil
    var color: String? = nil
    /// The workspace's registered key, a hint only (ORCH-1204): trusted after the person accepted its fingerprint.
    var signingKey: WorkspaceKey? = nil
    var can: WorkspaceCan? = nil
    /// ORCH-2846: the other workspaces on this phone the admin lets text this one both ways (relay `talks_with`);
    /// only these can be added to a chat this workspace hosts. nil from an older relay = none.
    var talksWith: [String]? = nil
    /// ORCH-3183: the relay says this workspace still sends the phones on the old path, so its chats here stay old
    /// until it runs `orch update` (relay `outdated`). nil from an older relay = not known.
    var outdated: Bool? = nil
    /// ORCH-3542 Start tab: the dashboard address the relay admin set (an https origin) and what the workspace
    /// pinned in Publish (relay `dashboard_url`, `pins`). nil from an older relay = none.
    var dashboardUrl: String? = nil
    var pins: [WorkspacePin]? = nil
    /// ORCH-4228: the workspace's open Spaces (relay `spaces`), oldest first. nil from an older relay = none.
    var spaces: [WorkspaceSpace]? = nil
    /// ORCH-4525: the person hid this workspace from their lists (kept on the relay, the same on every surface).
    /// nil from an older relay = shown, and Hide is not offered.
    var hidden: Bool? = nil
    /// ORCH-5923: its computer answers a search from the phone (relay `ticket_search`). false = its orch is too old;
    /// nil = the relay is too old.
    var ticketSearch: Bool? = nil
    var displayName: String { OrchMobile.displayName(name) }
    func isMuted(now: Date = Date()) -> Bool {
        MuteRules.isMuted(mutedUntil, now: now)
    }
    /// The same workspace, but for when it was last heard from.
    func sameExceptContact(_ other: Workspace) -> Bool {
        var other = other
        other.lastSeen = lastSeen; other.online = online
        return self == other
    }
    /// Online while the last call is at most 5 minutes old (Presence.swift).
    func presence(now: Date = Date()) -> Presence { Presence.of(lastSeen: lastSeen, now: now) }
}

extension Workspace {
    // Keep this initializer in an extension to preserve the memberwise initializer.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        description = try c.decodeIfPresent(String.self, forKey: .description)
        tags = try c.decode([String].self, forKey: .tags)
        online = try c.decode(Bool.self, forKey: .online)
        lastSeen = try c.decodeIfPresent(String.self, forKey: .lastSeen)
        openQuestions = try c.decode(Int.self, forKey: .openQuestions)
        mutedUntil = try c.decodeIfPresent(String.self, forKey: .mutedUntil)
        mobileMode = try c.decodeIfPresent(MobileMode.self, forKey: .mobileMode)
        icon = try c.decodeIfPresent(String.self, forKey: .icon)
        color = try c.decodeIfPresent(String.self, forKey: .color)
        can = try? c.decodeIfPresent(WorkspaceCan.self, forKey: .can)
        signingKey = try? c.decodeIfPresent(WorkspaceKey.self, forKey: .signingKey)
        talksWith = try? c.decodeIfPresent([String].self, forKey: .talksWith)
        outdated = try? c.decodeIfPresent(Bool.self, forKey: .outdated)
        dashboardUrl = try? c.decodeIfPresent(String.self, forKey: .dashboardUrl)
        pins = try? c.decodeIfPresent([WorkspacePin].self, forKey: .pins)
        spaces = (try? c.decodeIfPresent([WorkspaceSpace.Lossy].self, forKey: .spaces)).map(WorkspaceSpace.usable)
        hidden = try? c.decodeIfPresent(Bool.self, forKey: .hidden)
        ticketSearch = try? c.decodeIfPresent(Bool.self, forKey: .ticketSearch)
    }
}

/// One pinned page or app of a workspace (relay-api.md `PUT /v1/me/pins`, ORCH-3542).
struct WorkspacePin: Codable, Sendable, Equatable, Hashable {
    let kind: String
    let title: String
    let url: String
}

struct QuestionBody: Codable, Sendable, Equatable {
    let questionId: String
    let title: String?
    let text: String
    let options: [String]
    let recommended: String?
    /// option -> ticket_view attachment id shown next to it (A/B choices, approve with a preview).
    var previews: [String: String]? = nil
    /// Permission questions: what "Always" covers, shown as "Always allow <scope>".
    var scope: String? = nil
    var allowQuestion: Bool? = nil // allow_question via JSONCoding
    var review: Bool? = nil // review via JSONCoding
    var proposal: String? = nil
    var when: String? = nil
    var groupRef: GroupRef? = nil // group_ref via JSONCoding
    /// Review stack (relay-api.md "Review cards on the phone"). `digest` is echoed in a verdict; `card` / `cardFiles` via JSONCoding.
    var digest: String? = nil
    var card: ReviewCard? = nil
    var cardFiles: [CardFile]? = nil
    /// The task the question is about (relay-api.md "Questions"): `task` is its id, `about` its text. The Review stack groups by them.
    var about: String? = nil
    var task: String? = nil
    /// ORCH-2187 (Focused review F, relay-api.md "Questions"): the workspace has its decision-first switch on, with the helper's
    /// "If you wait" line and "What matters" facts. `decisionFirst` / `ifWait` via JSONCoding. Read through `ReviewStackRules.decisionFirst`.
    var decisionFirst: Bool? = nil
    var ifWait: String? = nil
    var facts: [String]? = nil
    /// ORCH-4413 (relay-api.md "Questions"): the Space the question's ticket is in. The workspace screen shows the open
    /// questions of a Space inside it (Spaces.swift), or as one row when the workspace sends no Space list (`SpaceQuestionRules`).
    var space: SpaceRef? = nil
    /// ORCH-6261 (relay-api.md "Questions"): another workspace's request, or the answer to one, drawn as tiles.
    /// `request_card` via JSONCoding.
    var requestCard: WorkspaceRequestCard? = nil
    /// ORCH-6361 (relay-api.md "Questions"): why the recommended option is suggested. Read through `SuggestionRules`.
    var because: String? = nil
}

/// A Space as a question names it: its id and its name (hidden and cut by the workspace like the title).
struct SpaceRef: Codable, Sendable, Equatable, Hashable {
    let id: String
    let name: String
}

extension QuestionBody {
    // Keep this initializer in an extension to preserve the memberwise initializer.
    // The three review fields are forgiving: a card this phone cannot read leaves a plain question (never a lost one).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        questionId = try c.decode(String.self, forKey: .questionId)
        title = try c.decodeIfPresent(String.self, forKey: .title)
        text = try c.decode(String.self, forKey: .text)
        options = try c.decode([String].self, forKey: .options)
        recommended = try c.decodeIfPresent(String.self, forKey: .recommended)
        previews = try c.decodeIfPresent([String: String].self, forKey: .previews)
        scope = try c.decodeIfPresent(String.self, forKey: .scope)
        allowQuestion = try c.decodeIfPresent(Bool.self, forKey: .allowQuestion)
        review = try c.decodeIfPresent(Bool.self, forKey: .review)
        proposal = try c.decodeIfPresent(String.self, forKey: .proposal)
        when = try c.decodeIfPresent(String.self, forKey: .when)
        groupRef = try c.decodeIfPresent(GroupRef.self, forKey: .groupRef)
        digest = try? c.decodeIfPresent(String.self, forKey: .digest)
        card = try? c.decodeIfPresent(ReviewCard.self, forKey: .card)
        cardFiles = try? c.decodeIfPresent([CardFile].self, forKey: .cardFiles)
        if card == nil { cardFiles = nil }
        about = try? c.decodeIfPresent(String.self, forKey: .about)
        task = try? c.decodeIfPresent(String.self, forKey: .task)
        // Forgiving like the review fields: a wrong type leaves the card as before, never a lost question.
        decisionFirst = try? c.decodeIfPresent(Bool.self, forKey: .decisionFirst)
        ifWait = try? c.decodeIfPresent(String.self, forKey: .ifWait)
        facts = try? c.decodeIfPresent([String].self, forKey: .facts)
        // Forgiving too: a Space this phone cannot read leaves the question in its own row, never a lost one.
        space = (try? c.decodeIfPresent(SpaceRef.self, forKey: .space)).flatMap(SpaceQuestionRules.usable)
        requestCard = try? c.decodeIfPresent(WorkspaceRequestCard.self, forKey: .requestCard)
        because = try? c.decodeIfPresent(String.self, forKey: .because)
    }
}

struct QuestionMessage: Codable, Sendable, Equatable {
    let schema: String
    let id: String
    let from: String
    let to: String
    let type: String
    let createdAt: String
    let ticket: String?
    let body: QuestionBody
    /// Display key like PIL-12 (optional: older workspaces do not send it).
    var key: String? = nil
    /// The workspace's signature (ORCH-1296), passed through by the relay unchanged; nil = unsigned.
    var envelope: SignedEnvelope? = nil
}

enum AnswerWord: String, Equatable {
    case once, always, no

    static func parse(_ value: String) -> AnswerWord? {
        if let wire = AnswerWord(rawValue: value) { return wire }
        let old = value.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ").lowercased()
        switch old {
        case "allow once": return .once
        case "always": return .always
        case "ignore", "no": return .no
        default: return nil
        }
    }
    var allowMode: String? { self == .no ? nil : self == .always ? "permanent" : "once" }
    /// approved events use once|always, while allow messages use once|permanent.
    var approvedMode: String? { self == .no ? nil : rawValue }
}

struct Question: Codable, Sendable, Equatable, Identifiable {
    let message: QuestionMessage
    let workspaceName: String
    var id: String { message.id }
    /// Compatibility for existing Chat cards; group cards must use isGroupAllow.
    var isLegacyAllow: Bool {
        guard message.body.allowQuestion == nil else { return false }
        let options = message.body.options.map { $0.lowercased() }
        return (options.contains("once") || options.contains("allow once")) && options.contains("always")
    }
    var isGroupAllow: Bool {
        message.body.allowQuestion == true && message.body.options.count == 3 &&
            Set(message.body.options) == Set(["once", "always", "no"])
    }
    var isReview: Bool {
        message.body.review == true && message.body.options.count == 2 &&
            Set(message.body.options) == Set(["accept", "changes"])
    }
    /// Only contract-valid proposals receive the ticket creation controls.
    var isMakeTicket: Bool {
        let body = message.body
        return body.proposal == "make_ticket" && body.options.count == 2 &&
            Set(body.options) == Set(["make", "not_now"]) &&
            body.questionId == "proposal-" + message.id &&
            (1...120).contains(body.title?.count ?? 0) &&
            message.ticket == nil && body.scope == nil && body.review == nil
    }
    var isAllow: Bool { isGroupAllow || isLegacyAllow }
    /// Labels never change the raw option sent to the relay.
    func label(_ option: String) -> String {
        guard isAllow else { return option }
        if option == "Once" { return "Allow once" } // Existing Chat option.
        switch AnswerWord.parse(option) {
        case .once: return "Allow once"
        case .always: return message.body.scope.map { "Always allow \($0)" } ?? "Always"
        case .no: return "No"
        case nil: return option
        }
    }
    /// The attachment id previewed next to an option, if any.
    func previewId(for option: String) -> String? { message.body.previews?[option] }
    var workspaceDisplayName: String { displayName(workspaceName) }
    /// Same ticket, same asker, same wording = the same question, even if the relay delivered it more than once.
    var contentKey: String { [message.from, message.ticket ?? "", message.body.questionId, message.body.text].joined(separator: "\u{1f}") }
}

extension Array where Element == Question {
    /// One card per message id and per identical question (newest message wins).
    func deduplicated() -> [Question] {
        var seenIDs = Set<String>(), seenContent = Set<String>(), out: [Question] = []
        for q in sorted(by: { $0.message.createdAt > $1.message.createdAt }) {
            guard seenIDs.insert(q.id).inserted, seenContent.insert(q.contentKey).inserted else { continue }
            out.append(q)
        }
        return out.sorted { $0.message.createdAt < $1.message.createdAt }
    }
}

/// The workspace outcome of a ticket proposal answer.
struct ProposalResult: Codable, Sendable, Equatable {
    let result: String
    var key: String? = nil
    var reason: String? = nil
}

/// A workspace took one of its questions back (relay-api.md "Question taken back"); `reason` is one plain line.
struct TakenBack: Codable, Sendable, Equatable {
    let reason: String
}

/// A workspace warns that a tool login, connection or key runs out soon or stopped working (contracts/tool-alert.md).
/// Only the tool's name, its state, the end date and ticket keys travel; never a secret.
struct ToolAlert: Codable, Sendable, Equatable {
    static let states: Set<String> = ["soon", "renew", "unreachable", "works"]
    let name: String
    let label: String
    let kind: String
    let state: String
    var endsAt: String? = nil
    var stops: [String] = []
    var noNewWork: Bool = false
    /// The contract's limits (message.schema.json `tool_alert`): a message that breaks one is not shown as a warning.
    static let maxLabel = 60
    static let maxStops = 20
    private static func matches(_ s: String, _ pattern: String) -> Bool {
        s.range(of: pattern, options: .regularExpression) != nil
    }
    /// Control, line-break, zero-width and bidi characters the label must not hold (the schema's label pattern).
    private static func isHidden(_ u: Unicode.Scalar) -> Bool {
        switch u.value {
        case 0x00...0x1f, 0x7f...0x9f, 0x61c, 0x200b...0x200f, 0x2028...0x2029, 0x202a...0x202e,
             0x2060...0x2064, 0x2066...0x2069, 0xfeff: return true
        default: return false
        }
    }
    var isValid: Bool {
        guard Self.matches(name, "^[a-z][a-z0-9-]{0,31}\\z"),
              !label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              label.unicodeScalars.count <= Self.maxLabel,
              label.unicodeScalars.allSatisfy({ !Self.isHidden($0) }),
              Self.states.contains(state), ["login", "connection", "key"].contains(kind),
              stops.count <= Self.maxStops, Set(stops).count == stops.count,
              stops.allSatisfy({ Self.matches($0, "^[A-Z0-9]{2,4}-[1-9][0-9]{0,8}\\z") })
        else { return false }
        if let e = endsAt, !Self.matches(e, "^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\\z") { return false }
        return true
    }
}

/// Where an inbox item is (ORCH-3430, message.schema.json `place`): a ticket of the workspace, or Chat.
struct SortedPlace: Codable, Sendable, Equatable, Hashable {
    let kind: String
    var ticket: String? = nil
    var key: String? = nil
    var title: String? = nil
    var isTicket: Bool { kind == "ticket" && ticket != nil }
}

/// "Sorted for you" (ORCH-3430, relay-api.md): the workspace's line under one of this phone's General texts.
struct SortedLine: Codable, Sendable, Equatable {
    let `where`: SortedPlace
    var why: String? = nil
    var bestGuess: Bool? = nil
    var unsure: Bool? = nil
    var options: [SortedPlace]? = nil
}

/// The person's Move of one of this phone's own General texts (`body.move`, ORCH-3430). `to`: a ticket id, chat or new.
struct ItemMove: Codable, Sendable, Equatable {
    let item: String
    let to: String
}

/// `GET /v1/phone/messages?workspace=&ticket=` (ORCH-6290): one ticket's page. `ticket` is missing when the relay is
/// too old to know the filter; the items are then the newest of all messages.
struct TicketMessagesPage: Decodable, Sendable {
    let items: [PhoneMessage]
    let next: String?
    var ticket: String? = nil
}

/// `GET /v1/phone/messages`: a text between this phone and a workspace (either direction).
struct TextBody: Codable, Sendable, Equatable {
    var proposalResult: ProposalResult? = nil
    var isProposalResult: Bool { proposalResult != nil }
    /// The workspace's result for a phone verdict (reply_to = the question): never chat, never unread.
    var reviewResult: ReviewResult? = nil
    var isReviewResult: Bool { reviewResult != nil }
    /// "Question taken back" (reply_to = the question): closes its card; never a bubble, never unread.
    var takenBack: TakenBack? = nil
    var isTakenBack: Bool { takenBack != nil }
    /// A tool warning (contracts/tool-alert.md): a row on the workspace, never a bubble, never unread. nil when malformed.
    var toolAlert: ToolAlert? = nil
    /// The text carried a `tool_alert` at all (a malformed one is ignored, but still never a bubble).
    var isToolAlert: Bool = false
    /// Where this phone's General text went (ORCH-3430): a quiet line under that text, never a bubble.
    var sorted: SortedLine? = nil
    /// The text carried `sorted` or `move` at all (a malformed one is ignored, but still never a bubble).
    var isSorting: Bool = false
    /// This phone's Move of one of its texts (ORCH-3430): never a bubble.
    var move: ItemMove? = nil
    /// This phone asked for a ticket's full page (`body.load`, ORCH-3541, Load on open): never a bubble.
    var isLoad: Bool = false
    /// This phone's extra take of the new topic its reply_to started (`body.join`, ORCH-3546): shown in that topic.
    var join: Bool? = nil
    /// Workspace texts that only update a card and never show as a chat bubble.
    /// This phone's share into the workspace's Inbox (`body.drop`, ORCH-4004): never a bubble, never a new topic.
    var isDrop: Bool = false
    /// The workspace's Inbox for this phone's Inbox tab (`body.inbox_view`, ORCH-4005): never a bubble. nil when malformed.
    var inboxView: InboxSnapshot? = nil
    /// This phone's action in its Inbox tab (`body.inbox`, ORCH-4005): never a bubble.
    var inbox: InboxAction? = nil
    /// The text carried `inbox` or `inbox_view` at all (a malformed one is ignored, but still never a bubble).
    var isInbox: Bool = false
    /// This phone's search over the tickets (`body.find`, ORCH-5923): never a bubble.
    var isFind: Bool = false
    var isSilentResult: Bool { isProposalResult || isReviewResult || isTakenBack || isToolAlert || isSorting || isLoad || isDrop || isInbox || isFind }
    /// Empty when the text only carries attachments, a voice memo, a location or feedback.
    var text: String = ""
    /// Work update about the message's ticket; nil on a plain text.
    var update: TextUpdate? = nil
    /// Set on the phone's own texts (the UUID of the outbox item).
    var clientId: String? = nil
    var general: Bool? = nil
    // Incoming Chat metadata: set by the workspace, kept in the saved copy (a phone send is a `SendRequest`, never this).
    var by: String? = nil
    var via: String? = nil
    var phone: String? = nil
    var day: String? = nil
    /// Workspace texts worth hearing (GET /v1/phone/speech/<id>).
    var speak: SpeakHint? = nil
    var attachments: [MessageAttachment] = []
    var voice: VoiceMemo? = nil
    var location: LocationShare? = nil
    var feedback: Feedback? = nil
    var ticketView: TicketSnapshot? = nil
    var group: GroupInfo? = nil
    var groupEvent: GroupEvent? = nil
    var origin: GroupOrigin? = nil
    var echoOf: String? = nil
    var toPerson: Bool? = nil
    var task: GroupTask? = nil
    var sharedFiles: [String]? = nil

    init(text: String = "", update: TextUpdate? = nil, clientId: String? = nil, general: Bool? = nil, speak: SpeakHint? = nil,
         attachments: [MessageAttachment] = [], voice: VoiceMemo? = nil, location: LocationShare? = nil, feedback: Feedback? = nil,
         ticketView: TicketSnapshot? = nil,
         group: GroupInfo? = nil, groupEvent: GroupEvent? = nil, by: String? = nil, via: String? = nil, phone: String? = nil,
         origin: GroupOrigin? = nil, echoOf: String? = nil, toPerson: Bool? = nil, task: GroupTask? = nil, sharedFiles: [String]? = nil, proposalResult: ProposalResult? = nil, reviewResult: ReviewResult? = nil, takenBack: TakenBack? = nil, toolAlert: ToolAlert? = nil) {
        self.proposalResult = proposalResult; self.reviewResult = reviewResult; self.takenBack = takenBack
        self.toolAlert = toolAlert; self.isToolAlert = toolAlert != nil
        self.text = text; self.update = update; self.clientId = clientId; self.general = general; self.speak = speak
        self.attachments = attachments; self.voice = voice; self.location = location; self.feedback = feedback; self.ticketView = ticketView
        self.group = group; self.groupEvent = groupEvent; self.by = by; self.via = via; self.phone = phone
        self.origin = origin; self.echoOf = echoOf; self.toPerson = toPerson; self.task = task; self.sharedFiles = sharedFiles
    }
    private enum CodingKeys: String, CodingKey {
        case text, update, clientId, general, speak, attachments, voice, location, feedback, ticketView, proposalResult, reviewResult, takenBack, toolAlert
        case sorted, move, load, join, drop, inbox, inboxView
        case group, groupEvent, by, via, phone, day, origin, echoOf, toPerson, task, sharedFiles, find
    }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        proposalResult = try? c.decodeIfPresent(ProposalResult.self, forKey: .proposalResult)
        if let result = proposalResult, !["made", "refused", "decided"].contains(result.result) { proposalResult = nil }
        reviewResult = try? c.decodeIfPresent(ReviewResult.self, forKey: .reviewResult)
        if let r = reviewResult, !ReviewResult.known.contains(r.result) { reviewResult = nil }
        takenBack = try? c.decodeIfPresent(TakenBack.self, forKey: .takenBack)
        if let t = takenBack, t.reason.isEmpty { takenBack = nil }
        isToolAlert = c.contains(.toolAlert)
        toolAlert = try? c.decodeIfPresent(ToolAlert.self, forKey: .toolAlert)
        if let a = toolAlert, !a.isValid { toolAlert = nil }
        isSorting = c.contains(.sorted) || c.contains(.move)
        sorted = try? c.decodeIfPresent(SortedLine.self, forKey: .sorted)
        move = try? c.decodeIfPresent(ItemMove.self, forKey: .move)
        isLoad = c.contains(.load)
        isDrop = c.contains(.drop)
        isInbox = c.contains(.inbox) || c.contains(.inboxView)
        isFind = c.contains(.find)
        inboxView = try? c.decodeIfPresent(InboxSnapshot.self, forKey: .inboxView)
        inbox = try? c.decodeIfPresent(InboxAction.self, forKey: .inbox)
        join = try? c.decodeIfPresent(Bool.self, forKey: .join)
        text = (try? c.decodeIfPresent(String.self, forKey: .text)) ?? ""
        update = try? c.decodeIfPresent(TextUpdate.self, forKey: .update)
        clientId = try? c.decodeIfPresent(String.self, forKey: .clientId)
        general = try? c.decodeIfPresent(Bool.self, forKey: .general)
        by = try? c.decodeIfPresent(String.self, forKey: .by)
        via = try? c.decodeIfPresent(String.self, forKey: .via)
        phone = try? c.decodeIfPresent(String.self, forKey: .phone)
        day = try? c.decodeIfPresent(String.self, forKey: .day)
        speak = try? c.decodeIfPresent(SpeakHint.self, forKey: .speak)
        attachments = (try? c.decodeIfPresent([MessageAttachment].self, forKey: .attachments)) ?? []
        voice = try? c.decodeIfPresent(VoiceMemo.self, forKey: .voice)
        location = try? c.decodeIfPresent(LocationShare.self, forKey: .location)
        feedback = try? c.decodeIfPresent(Feedback.self, forKey: .feedback)
        ticketView = try? c.decodeIfPresent(TicketSnapshot.self, forKey: .ticketView)
        group = try? c.decodeIfPresent(GroupInfo.self, forKey: .group)
        groupEvent = try? c.decodeIfPresent(GroupEvent.self, forKey: .groupEvent)
        origin = try? c.decodeIfPresent(GroupOrigin.self, forKey: .origin)
        echoOf = try? c.decodeIfPresent(String.self, forKey: .echoOf)
        toPerson = try? c.decodeIfPresent(Bool.self, forKey: .toPerson)
        task = try? c.decodeIfPresent(GroupTask.self, forKey: .task)
        sharedFiles = try? c.decodeIfPresent([String].self, forKey: .sharedFiles)
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(proposalResult, forKey: .proposalResult)
        try c.encodeIfPresent(reviewResult, forKey: .reviewResult)
        try c.encodeIfPresent(takenBack, forKey: .takenBack)
        try c.encodeIfPresent(toolAlert, forKey: .toolAlert)
        try c.encodeIfPresent(sorted, forKey: .sorted); try c.encodeIfPresent(move, forKey: .move)
        if isLoad { try c.encode(true, forKey: .load) }
        if isFind { try c.encode(true, forKey: .find) }
        if isDrop { try c.encode(true, forKey: .drop) }
        try c.encodeIfPresent(inboxView, forKey: .inboxView); try c.encodeIfPresent(inbox, forKey: .inbox)
        try c.encodeIfPresent(join, forKey: .join)
        if !text.isEmpty { try c.encode(text, forKey: .text) }
        try c.encodeIfPresent(update, forKey: .update); try c.encodeIfPresent(clientId, forKey: .clientId)
        try c.encodeIfPresent(general, forKey: .general); try c.encodeIfPresent(speak, forKey: .speak)
        if !attachments.isEmpty { try c.encode(attachments, forKey: .attachments) }
        try c.encodeIfPresent(voice, forKey: .voice); try c.encodeIfPresent(location, forKey: .location)
        try c.encodeIfPresent(feedback, forKey: .feedback); try c.encodeIfPresent(ticketView, forKey: .ticketView)
        // What a workspace's message says about its chat and group. The phone never sends a `TextBody` (a send is a
        // `SendRequest`); this is the copy it keeps on disk (LocalSnapshot), and a message older than the first page
        // is never loaded again: left out here, a dashboard line changed sides and a group message lost its group
        // after the next start.
        try c.encodeIfPresent(by, forKey: .by); try c.encodeIfPresent(via, forKey: .via)
        try c.encodeIfPresent(phone, forKey: .phone); try c.encodeIfPresent(day, forKey: .day)
        try c.encodeIfPresent(group, forKey: .group); try c.encodeIfPresent(groupEvent, forKey: .groupEvent)
        try c.encodeIfPresent(origin, forKey: .origin); try c.encodeIfPresent(echoOf, forKey: .echoOf)
        try c.encodeIfPresent(toPerson, forKey: .toPerson); try c.encodeIfPresent(task, forKey: .task)
        try c.encodeIfPresent(sharedFiles, forKey: .sharedFiles)
        // A hidden note the phone could not read is still a hidden note when it is read back: its key stays.
        if isToolAlert, toolAlert == nil { try c.encodeNil(forKey: .toolAlert) }
        if isSorting, sorted == nil, move == nil { try c.encodeNil(forKey: .sorted) }
        if isInbox, inboxView == nil, inbox == nil { try c.encodeNil(forKey: .inbox) }
    }
}
struct TextUpdate: Codable, Sendable, Equatable { let kind: String; var title: String? = nil }
struct SpeakHint: Codable, Sendable, Equatable { let lang: String; var summary: String? = nil }

/// A phone upload sent with a text (`body.attachments[]`).
struct MessageAttachment: Codable, Sendable, Equatable, Identifiable {
    enum Kind: String, Codable, Sendable { case image, file, voice }
    let blobId: String
    let kind: Kind
    let name: String
    let size: Int
    let mime: String
    /// Seconds. Sent whole (the form the phone signs).
    var duration: Double? = nil
    var id: String { blobId }

    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encode(blobId, forKey: .blobId); try c.encode(kind, forKey: .kind); try c.encode(name, forKey: .name)
        try c.encode(size, forKey: .size); try c.encode(mime, forKey: .mime)
        try c.encodeIfPresent(duration.map(WireNumber.whole), forKey: .duration)
    }
}
/// `body.voice`: the recording and what was said.
struct VoiceMemo: Codable, Sendable, Equatable {
    enum LangSource: String, Codable, Sendable { case detected, setting, corrected }
    let blobId: String
    let transcript: String
    let lang: String
    let langSource: LangSource
}
/// Numbers that are not whole, written so the phone can sign them (contracts/msgsig.md, Numbers with a fraction;
/// shared examples: msgsig-v1.json `whole_numbers`). Signed bytes hold whole numbers only, so a degree or a spot on a
/// page goes out in whole millionths (`lat_e6`, `x_e6`) and a length in whole seconds or metres.
enum WireNumber {
    /// The nearest whole millionth. Not a number, or far outside any real value: 0 or the limit, never a crash.
    static func e6(_ v: Double) -> Int {
        guard v.isFinite else { return 0 }
        return Int((min(1e9, max(-1e9, v)) * 1_000_000).rounded())
    }
    static func fromE6(_ n: Int) -> Double { Double(n) / 1_000_000 }
    /// The nearest whole number (a half goes up); anything above zero is at least 1, so a short recording has a length.
    static func whole(_ v: Double) -> Int {
        guard v.isFinite, v > 0 else { return 0 }
        return max(1, Int(min(1e9, v).rounded()))
    }
}

/// `body.location`. Sent as `lat_e6` / `lon_e6` (whole millionths of a degree) and whole metres; read in that form
/// or in degrees (`lat` / `lon`: phones before signing, and what this phone kept from before). Never both.
struct LocationShare: Codable, Sendable, Equatable {
    let latE6: Int
    let lonE6: Int
    var label: String? = nil
    var accuracyM: Double? = nil
    var lat: Double { WireNumber.fromE6(latE6) }
    var lon: Double { WireNumber.fromE6(lonE6) }

    init(lat: Double, lon: Double, label: String? = nil, accuracyM: Double? = nil) {
        latE6 = WireNumber.e6(lat); lonE6 = WireNumber.e6(lon); self.label = label
        self.accuracyM = accuracyM.map { Double(WireNumber.whole($0)) }
    }
    enum CodingKeys: String, CodingKey { case lat, lon, latE6, lonE6, label, accuracyM }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        let whole = c.contains(.latE6) || c.contains(.lonE6), degrees = c.contains(.lat) || c.contains(.lon)
        guard whole != degrees else {
            throw DecodingError.dataCorruptedError(forKey: .latE6, in: c, debugDescription: "A location has one form: lat_e6 and lon_e6, or lat and lon.")
        }
        if whole {
            latE6 = try c.decode(Int.self, forKey: .latE6); lonE6 = try c.decode(Int.self, forKey: .lonE6)
        } else {
            latE6 = WireNumber.e6(try c.decode(Double.self, forKey: .lat)); lonE6 = WireNumber.e6(try c.decode(Double.self, forKey: .lon))
        }
        label = try c.decodeIfPresent(String.self, forKey: .label)
        accuracyM = try c.decodeIfPresent(Double.self, forKey: .accuracyM)
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encode(latE6, forKey: .latE6); try c.encode(lonE6, forKey: .lonE6)
        try c.encodeIfPresent(label, forKey: .label)
        try c.encodeIfPresent(accuracyM.map(WireNumber.whole), forKey: .accuracyM)
    }
}
/// Feedback on one artifact revision (`body.feedback`). Never an approval to publish.
struct Feedback: Codable, Sendable, Equatable {
    enum Verdict: String, Codable, Sendable { case approve, changes }
    let artifactId: String
    let artifactRev: String
    let verdict: Verdict
    var pins: [Pin] = []
}
struct Pin: Codable, Sendable, Equatable {
    let n: Int
    let anchor: Anchor
    var text: String? = nil
    var voiceBlobId: String? = nil
    var transcript: String? = nil
}
/// Where a pin sits: html {selector and/or quote, offset, viewportW}, pdf {page, x, y}, image {x, y}; x/y are fractions 0..1.
/// The spot is sent as `x_e6` / `y_e6` (whole millionths, the form the phone signs) and read in that form or as
/// `x` / `y` (phones before signing); never both.
struct Anchor: Sendable, Equatable {
    enum Kind: String, Codable, Sendable { case html, pdf, image }
    let type: Kind
    var selector: String? = nil
    var quote: String? = nil
    var offset: Int? = nil
    var viewportW: Int? = nil
    var page: Int? = nil
    var x: Double? = nil
    var y: Double? = nil
}
extension Anchor: Codable {
    enum CodingKeys: String, CodingKey { case type, selector, quote, offset, viewportW, page, x, y, xE6, yE6 }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        type = try c.decode(Kind.self, forKey: .type)
        selector = try c.decodeIfPresent(String.self, forKey: .selector); quote = try c.decodeIfPresent(String.self, forKey: .quote)
        offset = try c.decodeIfPresent(Int.self, forKey: .offset); viewportW = try c.decodeIfPresent(Int.self, forKey: .viewportW)
        page = try c.decodeIfPresent(Int.self, forKey: .page)
        (x, y) = try Spot.decode(c, x: .x, y: .y, xE6: .xE6, yE6: .yE6)
    }
    func encode(to e: Encoder) throws {
        var c = e.container(keyedBy: CodingKeys.self)
        try c.encode(type, forKey: .type)
        try c.encodeIfPresent(selector, forKey: .selector); try c.encodeIfPresent(quote, forKey: .quote)
        try c.encodeIfPresent(offset, forKey: .offset); try c.encodeIfPresent(viewportW, forKey: .viewportW)
        try c.encodeIfPresent(page, forKey: .page)
        try c.encodeIfPresent(x.map(WireNumber.e6), forKey: .xE6); try c.encodeIfPresent(y.map(WireNumber.e6), forKey: .yE6)
    }
}
/// A spot on a page or picture in its one form on the wire: `x_e6` and `y_e6`, or `x` and `y`. A mix is refused.
enum Spot {
    static func decode<K: CodingKey>(_ c: KeyedDecodingContainer<K>, x: K, y: K, xE6: K, yE6: K) throws -> (Double?, Double?) {
        let whole = c.contains(xE6) || c.contains(yE6), parts = c.contains(x) || c.contains(y)
        if whole && parts {
            throw DecodingError.dataCorruptedError(forKey: xE6, in: c, debugDescription: "A spot has one form: x_e6 and y_e6, or x and y.")
        }
        if whole {
            return (WireNumber.fromE6(try c.decode(Int.self, forKey: xE6)), WireNumber.fromE6(try c.decode(Int.self, forKey: yE6)))
        }
        return (try c.decodeIfPresent(Double.self, forKey: x), try c.decodeIfPresent(Double.self, forKey: y))
    }
}

/// `{alg, public_key, key_id}` the relay lists for a workspace (a hint, never trust).
struct WorkspaceKey: Codable, Sendable, Equatable {
    let alg: String
    let publicKey: String
    let keyId: String
}

struct TextMessage: Codable, Sendable, Equatable {
    let id: String
    let from: String
    let to: String
    let type: String
    let createdAt: String
    let ticket: String?
    let body: TextBody
    var key: String? = nil
    /// The text this one answers or acknowledges (an ack/working update names the phone text it started).
    var replyTo: String? = nil
    /// The sender's signature (ORCH-1204), passed through by the relay unchanged; nil = unsigned.
    var envelope: SignedEnvelope? = nil
}
extension TextMessage {
    // Keep this initializer in an extension to preserve the memberwise initializer.
    /// ORCH-3550: the relay lists this phone's own texts with their envelope; one that carries a kept key (signed
    /// `ext.keep_key`) loses it here, so the value never reaches the saved message list (LocalSnapshot).
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        from = try c.decode(String.self, forKey: .from)
        to = try c.decode(String.self, forKey: .to)
        type = try c.decode(String.self, forKey: .type)
        createdAt = try c.decode(String.self, forKey: .createdAt)
        ticket = try c.decodeIfPresent(String.self, forKey: .ticket)
        body = try c.decode(TextBody.self, forKey: .body)
        key = try c.decodeIfPresent(String.self, forKey: .key)
        replyTo = try c.decodeIfPresent(String.self, forKey: .replyTo)
        envelope = KeyCarry.withoutKeptKey(try c.decodeIfPresent(SignedEnvelope.self, forKey: .envelope))
    }
}

struct PhoneMessage: Codable, Sendable, Equatable, Identifiable {
    let message: TextMessage
    let workspaceName: String
    /// Phone texts: when the receiving workspace acked it (the second tick). Null on workspace texts.
    var deliveredAt: String? = nil
    /// Phone texts: `body.client_id`.
    var clientId: String? = nil
    var id: String { message.id }
    var fromPhone: Bool { message.from.hasPrefix("ph_") }
    /// The workspace on the other side of the conversation.
    var workspaceId: String { fromPhone ? message.to : message.from }
}

/// `GET /v1/phone/updates`: one item per (workspace, ticket), its newest update first.
struct TicketUpdate: Codable, Sendable, Equatable, Identifiable {
    let id: String
    let workspace: String
    let workspaceName: String
    let ticket: String
    let kind: String
    let title: String?
    let text: String
    let replyTo: String?
    let at: String
    var key: String? = nil
    /// Snapshot of the ticket (tasks, history, proof). Optional: absent until the workspace sends it.
    var ticketView: TicketSnapshot? = nil
}

/// `body.ticket_view` of a work update (docs TECH-NOTES "What is new"). Every field is optional so the app works before and after it ships.
struct TicketSnapshot: Codable, Sendable, Equatable {
    struct Task: Codable, Sendable, Equatable {
        let text: String; var done: Bool
        var wontDo: Bool = false
        var reason: String? = nil
        init(text: String, done: Bool = false, wontDo: Bool = false, reason: String? = nil) {
            self.text = text; self.done = done
            self.wontDo = wontDo && !done
            self.reason = self.wontDo ? reason : nil
        }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            text = try c.decode(String.self, forKey: .text); done = (try? c.decodeIfPresent(Bool.self, forKey: .done)) ?? false
            wontDo = !done && ((try? c.decodeIfPresent(Bool.self, forKey: .wontDo)) ?? false)
            reason = wontDo ? (try? c.decodeIfPresent(String.self, forKey: .reason)) : nil
        }
        // JSONCoding converts wontDo to/from the wire key wont_do.
        enum CodingKeys: String, CodingKey { case text, done, wontDo, reason }
        func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: CodingKeys.self)
            try c.encode(text, forKey: .text); try c.encode(done, forKey: .done)
            if wontDo {
                try c.encode(true, forKey: .wontDo)
                try c.encodeIfPresent(reason, forKey: .reason)
            }
        }
    }
    struct Attachment: Codable, Sendable, Equatable, Identifiable {
        var kind: String = "file"      // image | link | file
        var title: String? = nil
        var url: String? = nil
        var blobId: String? = nil
        var name: String? = nil
        var size: Int? = nil
        var at: String? = nil
        /// Links only (from the workspace's link module): what the link is ("GitHub · Pull request"), the site or
        /// link-type icon key, the tile letters and the add-on's status. Older workspaces send none of them.
        var linkType: String? = nil
        var icon: String? = nil
        var mono: String? = nil
        var status: String? = nil
        /// Stable per artifact across revisions (`a_` + 12 hex), and this revision. Optional for older workspaces; feedback needs both.
        var artifactId: String? = nil
        var rev: String? = nil
        /// A page only: the id of its own picture, which stands right behind it in the list (one result, not two).
        var preview: String? = nil
        /// image | file are blobs; link | html | pr | commit are addresses.
        var isBlob: Bool { kind == "image" || kind == "file" }
        var id: String { artifactId ?? [kind, blobId ?? url ?? name ?? title ?? "", at ?? ""].joined(separator: "|") }
        /// What a person reads: the proof title, else the file name.
        var label: String? { title ?? name }
        init(kind: String = "file", title: String? = nil, url: String? = nil, blobId: String? = nil, name: String? = nil, size: Int? = nil, at: String? = nil,
             linkType: String? = nil, icon: String? = nil, mono: String? = nil, status: String? = nil, artifactId: String? = nil, rev: String? = nil) {
            self.artifactId = artifactId; self.rev = rev
            self.kind = kind; self.title = title; self.url = url; self.blobId = blobId; self.name = name; self.size = size; self.at = at
            self.linkType = linkType; self.icon = icon; self.mono = mono; self.status = status
        }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            kind = (try? c.decodeIfPresent(String.self, forKey: .kind)) ?? "file"
            title = try? c.decodeIfPresent(String.self, forKey: .title); url = try? c.decodeIfPresent(String.self, forKey: .url)
            blobId = try? c.decodeIfPresent(String.self, forKey: .blobId); name = try? c.decodeIfPresent(String.self, forKey: .name)
            size = try? c.decodeIfPresent(Int.self, forKey: .size); at = try? c.decodeIfPresent(String.self, forKey: .at)
            linkType = try? c.decodeIfPresent(String.self, forKey: .linkType); icon = try? c.decodeIfPresent(String.self, forKey: .icon)
            mono = try? c.decodeIfPresent(String.self, forKey: .mono); status = try? c.decodeIfPresent(String.self, forKey: .status)
            artifactId = try? c.decodeIfPresent(String.self, forKey: .artifactId); rev = try? c.decodeIfPresent(String.self, forKey: .rev)
            preview = try? c.decodeIfPresent(String.self, forKey: .preview)
        }
        enum CodingKeys: String, CodingKey { case kind, title, url, blobId, name, size, at, linkType = "label", icon, mono, status, artifactId = "id", rev, preview }
    }
    struct Line: Codable, Sendable, Equatable, Identifiable {
        var at: String? = nil
        var by: String? = nil      // who (a name)
        var role: String? = nil    // agent | person
        var text: String
        /// A real chat message (history `chat_message`): the ticket chat shows it as a bubble with its name.
        var chat: Bool = false
        /// The chat line's stable id (`m_…`); the same as the relay message id when it also came as a message.
        var messageId: String? = nil
        /// The name the person typed on the dashboard: shown as typed, marked "not signed in". Never an identity.
        var name: String? = nil
        var id: String { messageId ?? ((at ?? "") + "|" + (by ?? "") + "|" + text) }
        init(at: String? = nil, by: String? = nil, role: String? = nil, text: String, chat: Bool = false, messageId: String? = nil, name: String? = nil) {
            self.at = at; self.by = by; self.role = role; self.text = text; self.chat = chat; self.messageId = messageId; self.name = name
        }
        init(from d: Decoder) throws {
            let c = try d.container(keyedBy: CodingKeys.self)
            at = try? c.decodeIfPresent(String.self, forKey: .at)
            let who = try? c.decodeIfPresent(String.self, forKey: .who), b = try? c.decodeIfPresent(String.self, forKey: .by)
            by = who ?? b; role = try? c.decodeIfPresent(String.self, forKey: .role)
            text = try c.decode(String.self, forKey: .text)
            chat = ((try? c.decodeIfPresent(Bool.self, forKey: .chat)) ?? nil) == true
            if chat {
                messageId = (try? c.decodeIfPresent(String.self, forKey: .messageId)) ?? nil
                name = ((try? c.decodeIfPresent(String.self, forKey: .name)) ?? nil).flatMap { ChatNames.clean($0) }
            }
        }
        enum CodingKeys: String, CodingKey { case at, by, who, role, text, chat, messageId = "id", name }
        func encode(to e: Encoder) throws {
            var c = e.container(keyedBy: CodingKeys.self)
            try c.encodeIfPresent(at, forKey: .at); try c.encodeIfPresent(by, forKey: .who); try c.encodeIfPresent(role, forKey: .role); try c.encode(text, forKey: .text)
            if chat { try c.encode(true, forKey: .chat); try c.encodeIfPresent(messageId, forKey: .messageId); try c.encodeIfPresent(name, forKey: .name) }
        }
    }
    var title: String? = nil
    var status: String? = nil
    var agent: String? = nil
    var summary: String? = nil
    var checklist: [Task] = []
    var done: Int? = nil
    var total: Int? = nil
    /// Steps a person declined ("Won't do"); optional on the wire, absent = count from the checklist.
    var wontDo: Int? = nil
    var running: Bool? = nil
    var started: Bool? = nil
    /// The helper at work that this person may stop (ORCH-5928, message-standard.md §5.7); nil = nothing to stop, or an
    /// older workspace or server.
    var run: Run? = nil
    /// Kept on the phone: the last run this ticket named, so a Stop of an earlier one is over when it ends.
    var ran: String? = nil
    struct Run: Codable, Sendable, Equatable {
        let id: String
        var since: String? = nil
        var doing: String? = nil
    }
    var attachments: [Attachment] = []
    var historyTail: [Line] = []
    /// What the ticket points at (web addresses, other tickets, files it produced, project files). Unknown kinds are left out.
    var refs: [TicketRef] = []
    var results: [TicketResult] = []
    var light: Bool? = nil
    /// The ticket's due, `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM` (workspace local time); full snapshots only. Words: `TicketDue.words`.
    var due: String? = nil
    /// Where Prepare stands on a saved ticket in Backlog (ORCH-742); full snapshots only. Words: `PrepareRules`.
    var prepare: TicketPrepare? = nil
    /// What Prepare read (ORCH-740/742): the What I found row and sheet; full snapshots only.
    var found: TicketFound? = nil
    /// ORCH-3550: the workspace keeps a key sent from this phone out of its files (`keeps_keys`); only then the phone
    /// offers "Keep it as a key". Never encoded back: it only says what the workspace can.
    var keepsKeys: Bool? = nil
    /// Files of the ticket that stay on the computer (ORCH-3541: a PDF, an Office file, one the secret check can't read);
    /// full snapshots only. Shown as On the computer only, never downloaded.
    var away: [AwayFile] = []
    /// How many files the ticket has (ORCH-3541); more than attachments + away = the list was cut to fit.
    var filesTotal: Int? = nil

    struct AwayFile: Codable, Sendable, Equatable, Hashable {
        let name: String
        var size: Int? = nil
        var at: String? = nil
        var why: String = "kind"

        /// ORCH-5924/5925: a tap fetches it from the computer. One the check of the computer keeps back (it may hold a
        /// password, nothing can read it) stays there; the row says why.
        var canFetch: Bool { why != "secret" && why != "unreadable" && (size ?? 0) <= SendRequest.maxBlobBytes }
        /// The name in a message as something to tap (`ArtifactMentions`), like the files that are here.
        var mention: Attachment { Attachment(kind: "away", name: name, size: size, at: at) }
        var id: String { mention.id }
    }
    /// The files a message may name: the ones that are here first, then the ones a tap fetches.
    var tappable: [Attachment] { attachments + away.filter(\.canFetch).map(\.mention) }

    init(title: String? = nil, status: String? = nil, agent: String? = nil, summary: String? = nil, checklist: [Task] = [],
         running: Bool? = nil, started: Bool? = nil, attachments: [Attachment] = [], historyTail: [Line] = [], refs: [TicketRef] = [], results: [TicketResult] = [], light: Bool? = nil,
         due: String? = nil) {
        self.due = due
        self.refs = refs; self.results = light == true ? [] : results; self.light = light
        self.title = title; self.status = status; self.agent = agent; self.summary = summary; self.checklist = checklist
        self.done = checklist.filter(\.done).count; self.total = checklist.count
        let declined = checklist.filter(\.wontDo).count; self.wontDo = declined > 0 ? declined : nil
        self.running = running; self.started = started; self.attachments = attachments; self.historyTail = historyTail
    }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        title = try? c.decodeIfPresent(String.self, forKey: .title)
        status = try? c.decodeIfPresent(String.self, forKey: .status)
        agent = try? c.decodeIfPresent(String.self, forKey: .agent)
        summary = try? c.decodeIfPresent(String.self, forKey: .summary)
        checklist = (try? c.decodeIfPresent([Task].self, forKey: .checklist)) ?? []
        done = try? c.decodeIfPresent(Int.self, forKey: .done)
        total = try? c.decodeIfPresent(Int.self, forKey: .total)
        wontDo = (try? c.decodeIfPresent(Int.self, forKey: .wontDo)).flatMap { $0 >= 0 ? $0 : nil }
        running = try? c.decodeIfPresent(Bool.self, forKey: .running)
        started = try? c.decodeIfPresent(Bool.self, forKey: .started)
        run = try? c.decodeIfPresent(Run.self, forKey: .run)
        ran = try? c.decodeIfPresent(String.self, forKey: .ran)
        attachments = (try? c.decodeIfPresent([Attachment].self, forKey: .attachments)) ?? []
        historyTail = (try? c.decodeIfPresent([Line].self, forKey: .historyTail)) ?? []
        refs = TicketRef.decodeList(c, forKey: .refs)
        light = try? c.decodeIfPresent(Bool.self, forKey: .light)
        due = try? c.decodeIfPresent(String.self, forKey: .due)
        prepare = try? c.decodeIfPresent(TicketPrepare.self, forKey: .prepare)
        found = try? c.decodeIfPresent(TicketFound.self, forKey: .found)
        keepsKeys = try? c.decodeIfPresent(Bool.self, forKey: .keepsKeys)
        results = light == true ? [] : TicketResult.decodeList(c, forKey: .results)
        if light != true {   // one malformed row skips only itself
            away = ((try? c.decodeIfPresent([JSONValue].self, forKey: .away)) ?? []).prefix(50).compactMap { v in
                guard let data = try? JSONEncoder().encode(v) else { return nil }
                return try? JSONCoding.decoder.decode(AwayFile.self, from: data)
            }.filter { !$0.name.isEmpty }
            filesTotal = (try? c.decodeIfPresent(Int.self, forKey: .filesTotal)).flatMap { $0 >= 0 ? $0 : nil }
        }
    }
    enum CodingKeys: String, CodingKey { case title, status, agent, summary, checklist, done, total, wontDo, running, started, run, ran, attachments, historyTail, refs, results, light, due, prepare, found, away, filesTotal, keepsKeys }
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(title, forKey: .title)
        try c.encodeIfPresent(status, forKey: .status)
        try c.encodeIfPresent(agent, forKey: .agent)
        try c.encodeIfPresent(summary, forKey: .summary)
        try c.encodeIfPresent(done, forKey: .done)
        try c.encodeIfPresent(total, forKey: .total)
        try c.encodeIfPresent(wontDo, forKey: .wontDo)
        try c.encodeIfPresent(running, forKey: .running)
        try c.encodeIfPresent(started, forKey: .started)
        try c.encodeIfPresent(run, forKey: .run)
        try c.encodeIfPresent(ran, forKey: .ran)
        try c.encodeIfPresent(light, forKey: .light)
        try c.encodeIfPresent(due, forKey: .due)
        try c.encodeIfPresent(prepare, forKey: .prepare)
        try c.encodeIfPresent(found, forKey: .found)
        try c.encode(checklist, forKey: .checklist)
        try c.encode(attachments, forKey: .attachments)
        try c.encode(historyTail, forKey: .historyTail)
        try c.encode(refs, forKey: .refs)
        if light != true, !results.isEmpty { try c.encode(results, forKey: .results) }
        if light != true, !away.isEmpty { try c.encode(away, forKey: .away) }
        if light != true { try c.encodeIfPresent(filesTotal, forKey: .filesTotal) }
    }
    /// Load on open (ORCH-3541): an ordinary full page (a result, a chat line) carries only the files marked for the phone
    /// and no `files_total`; the page the person loaded carries all of them. Until the next loaded page, the loaded files
    /// stay: attachments the new page does not have (by id) are kept after its own, `away` and `filesTotal` too.
    func keepingLoadedFiles(of older: TicketSnapshot?) -> TicketSnapshot {
        guard let older, older.filesTotal != nil, filesTotal == nil, light != true else { return self }
        var result = self
        let ids = Set(attachments.compactMap(\.artifactId))
        result.attachments += older.attachments.filter { a in a.artifactId.map { !ids.contains($0) } ?? false }
        result.attachments = Array(result.attachments.prefix(50))
        result.away = older.away
        result.filesTotal = older.filesTotal
        return result
    }

    /// Quiet light views update only the fields they carry, preserving the full ticket details.
    func overlaid(on base: TicketSnapshot?) -> TicketSnapshot {
        guard light == true, var result = base else { return self }
        func nonempty(_ value: String?) -> String? {
            guard let value, !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
            return value
        }
        result.title = nonempty(title) ?? result.title
        result.status = nonempty(status) ?? result.status
        result.agent = nonempty(agent) ?? result.agent
        result.summary = nonempty(summary) ?? result.summary
        result.running = running ?? result.running
        result.started = started ?? result.started
        result.run = run   // no run named = no helper to stop
        result.light = nil
        return result
    }

    /// The history window holds only the newest chat lines (#2372): chat lines an earlier snapshot of this ticket
    /// showed and this one no longer holds stay in view, oldest first and before this window, merged by id.
    static let chatKept = 200
    func keepingChat(of older: TicketSnapshot?) -> TicketSnapshot {
        guard let older else { return self }
        let ids = Set(historyTail.map(\.id))
        let gone = older.historyTail.filter { $0.chat && !ids.contains($0.id) }
        guard !gone.isEmpty else { return self }
        var result = self
        let kept = historyTail.filter(\.chat).count
        result.historyTail = Array(gone.suffix(max(0, Self.chatKept - kept))) + historyTail
        return result
    }

    /// ORCH-2540: the workspace puts a shared file's key only on snapshots it sends to this one phone, never on a
    /// broadcast to all phones (other systems may read those). A newer snapshot that brings the same shared file
    /// link without its key keeps the key an earlier snapshot of this ticket gave.
    func keepingLinkKeys(of older: TicketSnapshot?) -> TicketSnapshot {
        guard let older else { return self }
        var known: [String: String] = [:]
        for a in older.attachments {
            guard let raw = a.url, let u = URL(string: raw), PublishLink(u) != nil else { continue }
            known[Self.address(raw)] = raw
        }
        guard !known.isEmpty else { return self }
        var result = self
        result.attachments = attachments.map { a in
            guard let raw = a.url, let u = URL(string: raw), PublishLink(u) == nil, PublishLink.isPublishedFile(u),
                  let keyed = known[Self.address(raw)] else { return a }
            var b = a; b.url = keyed; return b
        }
        return result
    }
    /// The link without its `#` part.
    static func address(_ raw: String) -> String { String(raw.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false).first ?? "") }

    /// Steps done with proof (a Won't do step is not counted).
    var doneCount: Int { done ?? checklist.filter(\.done).count }
    var wontDoCount: Int { wontDo ?? checklist.filter(\.wontDo).count }
    var totalCount: Int { total ?? checklist.count }
}

/// Prepare on a saved ticket (ORCH-742, look B): the state the workspace sends while the ticket is in Backlog.
struct TicketPrepare: Codable, Sendable, Equatable {
    var state: String
    var at: String? = nil
}

/// What I found (ORCH-740/742): the sources Prepare read or could not open, and the key facts. Written by a helper:
/// plain text, information only; links are http(s) only.
struct TicketFound: Codable, Sendable, Equatable {
    struct Source: Codable, Sendable, Equatable {
        var name: String
        var link: String? = nil
        var opened: Bool
        var lines: String? = nil
        var why: String? = nil
        /// Only a web address opens; anything else stays text.
        var webURL: URL? {
            guard let link, let url = URL(string: link), ["http", "https"].contains(url.scheme?.lowercased() ?? "") else { return nil }
            return url
        }
    }
    var sources: [Source] = []
    var facts: [String] = []
    var at: String? = nil
    init(sources: [Source] = [], facts: [String] = [], at: String? = nil) { self.sources = sources; self.facts = facts; self.at = at }
    init(from d: Decoder) throws {
        let c = try d.container(keyedBy: CodingKeys.self)
        // one bad source never hides the others
        sources = ((try? c.decodeIfPresent([Lenient<Source>].self, forKey: .sources)) ?? []).compactMap(\.value).filter { !$0.name.isEmpty }
        facts = ((try? c.decodeIfPresent([Lenient<String>].self, forKey: .facts)) ?? []).compactMap(\.value).filter { !$0.isEmpty }
        at = try? c.decodeIfPresent(String.self, forKey: .at)
    }
    enum CodingKeys: String, CodingKey { case sources, facts, at }
    var read: [Source] { sources.filter(\.opened) }
    var closed: [Source] { sources.filter { !$0.opened } }
    struct Lenient<T: Decodable & Sendable>: Decodable, Sendable {
        let value: T?
        init(from d: Decoder) throws { value = try? T(from: d) }
    }
}

/// The phone's words for Prepare, the same as the dashboard (look B picked by the owner 19 Nov).
enum PrepareRules {
    enum Mark: Equatable { case preparing, prepared }
    /// Preparing (in line or reading) or Prepared under the title, only while the ticket is saved in Backlog.
    static func mark(_ view: TicketSnapshot?) -> Mark? {
        guard let view, view.status == "open", let state = view.prepare?.state else { return nil }
        switch state {
        case "waiting", "preparing": return .preparing
        case "prepared": return .prepared
        default: return nil
        }
    }
    static func word(_ mark: Mark) -> String { mark == .preparing ? "Preparing" : "☰ Prepared" }
    /// The What I found row: "2 sources" and "1 could not be opened"; nil when there is nothing to show.
    static func foundRow(_ found: TicketFound?) -> (count: String, closed: String?)? {
        guard let found, !(found.sources.isEmpty && found.facts.isEmpty) else { return nil }
        let n = found.read.count
        let count = n == 0 ? "Nothing read" : n == 1 ? "1 source" : "\(n) sources"
        return (count, found.closed.isEmpty ? nil : "\(found.closed.count) could not be opened")
    }
}

/// The plain words for a ticket's due, the same rules as the dashboard and the CLI: with a time "Due 18:30" (today),
/// "Due Mon 18:30" (within a week), "Due 14 Nov 2026, 18:30" (further), "Late since ..." once it has passed on a ticket
/// that is not done or dropped; a day only reads "Due today" / "Due Mon 16 Nov" / "Late since Sat 14 Nov".
/// Pure: the clock and calendar come in, so tests fix them. A value that is not a due gives nil.
enum TicketDue {
    private static let days = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    private static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    private static func number(_ text: Substring, digits: Int) -> Int? {
        guard text.count == digits, text.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
        return Int(text)
    }

    static func words(_ due: String?, status: String?, now: Date = Date(), calendar: Calendar = .current) -> String? {
        guard let due, due.count == 10 || due.count == 16 else { return nil }
        let day = due.prefix(10).split(separator: "-", omittingEmptySubsequences: false)
        guard day.count == 3, let y = number(day[0], digits: 4), let m = number(day[1], digits: 2), let d = number(day[2], digits: 2) else { return nil }
        var clock: (hour: Int, minute: Int)?
        if due.count == 16 {
            let rest = due.dropFirst(10)
            let hm = rest.dropFirst().split(separator: ":", omittingEmptySubsequences: false)
            guard rest.first == "T", hm.count == 2, let h = number(hm[0], digits: 2), let mi = number(hm[1], digits: 2), h < 24, mi < 60 else { return nil }
            clock = (h, mi)
        }
        guard let at = calendar.date(from: DateComponents(year: y, month: m, day: d, hour: clock?.hour ?? 0, minute: clock?.minute ?? 0)) else { return nil }
        let parts = calendar.dateComponents([.year, .month, .day], from: at)
        guard parts.year == y, parts.month == m, parts.day == d else { return nil }  // 2026-02-31 is no day
        let gap = calendar.dateComponents([.day], from: calendar.startOfDay(for: now), to: calendar.startOfDay(for: at)).day ?? 0
        let closed = status == "done" || status == "dropped"
        let weekday = days[max(0, min(6, calendar.component(.weekday, from: at) - 1))]
        let month = months[max(0, min(11, m - 1))]
        guard let clock else {
            let late = gap < 0 && !closed
            if gap == 0 { return "Due today" }
            return (late ? "Late since " : "Due ") + "\(weekday) \(d) \(month)"
        }
        let hm = String(format: "%02d:%02d", clock.hour, clock.minute)
        let when = gap == 0 ? hm : abs(gap) < 7 ? "\(weekday) \(hm)" : "\(d) \(month) \(y), \(hm)"
        return (at < now && !closed ? "Late since " : "Due ") + when
    }
}

struct IdResponse: Decodable, Sendable { let id: String }

/// Stored in the Keychain: the one thing the app remembers.
struct Credentials: Codable, Sendable, Equatable {
    let relay: URL
    let phoneId: String
    let token: String
    let phoneName: String
}

enum JSONCoding {
    static let decoder: JSONDecoder = {
        let d = JSONDecoder(); d.keyDecodingStrategy = .convertFromSnakeCase; return d
    }()
    static let encoder: JSONEncoder = {
        let e = JSONEncoder(); e.keyEncodingStrategy = .convertToSnakeCase; return e
    }()
}

/// Human wording for "last seen".
func lastSeenText(_ iso: String?, online: Bool, now: Date = Date()) -> String {
    if online { return "Online" }
    guard let iso, let date = SharedISO.iso.date(from: iso) else { return "Asleep. Questions arrive when it wakes up." }
    return "Asleep, last seen " + SharedISO.relative.localizedString(for: date, relativeTo: now)
}

/// `POST /v1/phone/transcribe` answer.
struct Transcript: Decodable, Equatable, Sendable {
    let text: String
    let language: String?
    let duration: Double?
}

/// `GET/PATCH /v1/phone/settings`.
struct PhoneSettings: Codable, Sendable, Equatable {
    enum Speak: String, Codable, Sendable, CaseIterable { case auto, always, never }
    var speak: Speak = .auto
    var swissGerman: Bool = false
    var ttsCapUsd: Double = 10
    var ttsUsedUsdMonth: Double = 0
    var muteAllUntil: String? = nil
    var groupMutes: [GroupMute]? = nil
    /// Tickets whose news ring for this person (ORCH-5921). nil = an older relay.
    var ticketNews: [TicketNews]? = nil
    /// What the relay knows this phone reads (ORCH-2622). nil = an older relay that does not take it: v1 only.
    var msg: V2Caps? = nil
    /// Read-aloud budget left this month (never below 0).
    var ttsLeftUsd: Double { max(0, ttsCapUsd - ttsUsedUsdMonth) }
}
/// Body of `PATCH /v1/phone/settings`: at least one field.
struct SettingsPatch: Codable, Sendable, Equatable {
    var speak: PhoneSettings.Speak? = nil
    var swissGerman: Bool? = nil
    var ttsCapUsd: Double? = nil
    /// What this phone reads (message-standard.md §7.2).
    var msg: V2Caps? = nil
    var isValid: Bool { (speak != nil || swissGerman != nil || ttsCapUsd != nil || msg != nil) && (ttsCapUsd.map { $0 >= 0 && $0 <= 100 } ?? true) }
}
/// `POST /v1/phone/blobs`.
/// The wire envelope of a signed message: `{sig_v, key_id, signed, sig}` (contracts/msgsig.md).
struct SignedEnvelope: Codable, Sendable, Equatable {
    let sigV: Int
    let keyId: String
    let signed: String
    let sig: String
    /// The wire object `MessageSignature.readEnvelope` reads.
    var wire: [String: Any] { ["sig_v": sigV, "key_id": keyId, "signed": signed, "sig": sig] }
}
struct BlobUpload: Codable, Sendable, Equatable { let blobId: String; let size: Int; let sha256: String }
/// `POST /v1/phone/send` and `/answer`: `duplicate` is true when the relay already had this client_id.
struct SendReceipt: Codable, Sendable, Equatable {
    let id: String; var clientId: String? = nil; var duplicate: Bool? = nil
    /// The relay kept the request's team choice (ORCH-1175); nil from an older relay.
    var team: Bool? = nil
}
/// `team` of `POST /v1/phone/send`: a workspace to add to the ticket chat and/or the members asked with @.
struct TeamChoice: Codable, Sendable, Equatable {
    var add: String? = nil
    var mentions: [String]? = nil
    var isValid: Bool {
        let ws = { (s: String) in s.range(of: "^ws_[a-z0-9]{10}$", options: .regularExpression) != nil }
        guard add != nil || mentions != nil else { return false }
        if let a = add, !ws(a) { return false }
        if let m = mentions, m.isEmpty || m.count > 7 || Set(m).count != m.count || !m.allSatisfy(ws) { return false }
        return true
    }
}
/// `POST /v1/phone/invitations/redeem`.
struct RedeemResponse: Codable, Sendable, Equatable { let workspaces: [WorkspaceRef] }

/// Body of `PATCH /v1/phone/workspaces/<ws>`: `muted_until` is always sent (null = unmute).
enum Mute: Equatable, Sendable {
    case off, forever, until(Date)
    var wire: String? {
        switch self {
        case .off: nil
        case .forever: "forever"
        case .until(let d): ISO8601DateFormatter().string(from: d)
        }
    }
}

/// `POST /v1/phone/send` (phone-api.schema.json, send_request). Built by the Outbox from a draft; `validate()` mirrors the relay's 422 rules.
struct SendRequest: Codable, Sendable, Equatable {
    let to: String
    let clientId: String
    var text: String? = nil
    var ticket: String? = nil
    var general: Bool? = nil
    /// Explicit new-topic choice; nil preserves older callers and workspace defaults.
    var humanReview: Bool? = nil
    var replyTo: String? = nil
    var attachments: [MessageAttachment]? = nil
    var voice: VoiceMemo? = nil
    var location: LocationShare? = nil
    var feedback: Feedback? = nil
    /// The phone's signature over the message it wrote (ORCH-1204, contracts/msgsig.md); nil = unsigned.
    var envelope: SignedEnvelope? = nil
    /// The person's Add / @ choice in a ticket chat (team chat step 2, ORCH-1175): needs text and a ticket.
    var team: TeamChoice? = nil
    /// The person's Move of one of this phone's own General texts (ORCH-3430): general true and nothing else.
    var move: ItemMove? = nil
    /// Load on open (ORCH-3541): the person opened this ticket; the workspace sends its full page. Only with a ticket.
    var load: Bool? = nil
    /// The one file of that ticket the person tapped (ORCH-5924): its name as the ticket's page wrote it. Only with `load`.
    var loadFile: LoadFile? = nil
    struct LoadFile: Codable, Sendable, Equatable { let name: String; var at: String? = nil }
    /// An extra take of the new topic `replyTo` started, sent before its ack (ORCH-3546). Only with replyTo, no ticket, no general.
    var join: Bool? = nil
    /// Send to orch (ORCH-4004): what the person shared from another app goes to the workspace's Inbox, never to a helper
    /// until it is on a ticket. With text, files or voice and an optional picked ticket; nothing else.
    var drop: Bool? = nil
    /// The person's action in the phone's Inbox tab (ORCH-4005): general true, a client_id and nothing else.
    var inbox: InboxAction? = nil
    /// A search over the workspace's tickets (ORCH-5923): general true, a client_id and nothing else.
    var find: FindWords? = nil

    enum Problem: Error, Equatable { case nothingToSend, badTarget, badLocation, generalWithTicket, feedbackNeedsTicket, badClientId, tooManyAttachments, attachmentTooBig, badFeedback, badTeam, badMove, badLoad, badJoin, badDrop, badInbox, badFind }
    static let maxBlobBytes = 25 * 1024 * 1024
    static func isClientId(_ s: String) -> Bool { s.range(of: "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", options: .regularExpression) != nil }

    func validate() throws {
        guard Self.isClientId(clientId) else { throw Problem.badClientId }
        guard to.range(of: "^ws_[a-z0-9]{10}$", options: .regularExpression) != nil else { throw Problem.badTarget }
        if let l = location, !(-90...90).contains(l.lat) || !(-180...180).contains(l.lon) { throw Problem.badLocation }
        if let f = find {
            guard f.isValid, general == true, ticket == nil, replyTo == nil, text == nil, attachments == nil, voice == nil,
                  location == nil, feedback == nil, team == nil, humanReview == nil, move == nil, load == nil, join == nil,
                  drop == nil, inbox == nil else { throw Problem.badFind }
            return
        }
        if let a = inbox {   // the workspace checks every item and ticket again
            guard a.isValid, general == true, ticket == nil, replyTo == nil, text == nil, attachments == nil, voice == nil,
                  location == nil, feedback == nil, team == nil, humanReview == nil, move == nil, load == nil, join == nil,
                  drop == nil else { throw Problem.badInbox }
            return
        }
        if let m = move {   // the relay checks the item's exact id
            guard general == true, ticket == nil, replyTo == nil, text == nil, attachments == nil, voice == nil, location == nil,
                  feedback == nil, team == nil, humanReview == nil, SortedRules.isMoveTarget(m.to),
                  m.item.range(of: "^m_[a-z0-9]{1,32}$", options: .regularExpression) != nil else { throw Problem.badMove }
            return
        }
        if let j = join {
            guard j, ticket == nil, general != true, let r = replyTo, r.range(of: "^m_[a-z0-9]{1,32}$", options: .regularExpression) != nil,
                  move == nil, load == nil, feedback == nil, team == nil, humanReview == nil else { throw Problem.badJoin }
        }
        if let f = loadFile, load != true || f.name.isEmpty || f.name.count > 255 { throw Problem.badLoad }
        if let l = load {
            guard l, let t = ticket, t.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil, general != true,
                  replyTo == nil, text == nil, attachments == nil, voice == nil, location == nil, feedback == nil, team == nil,
                  humanReview == nil, move == nil else { throw Problem.badLoad }
            return
        }
        if let d = drop {
            guard d, general != true, replyTo == nil, move == nil, load == nil, join == nil, feedback == nil, team == nil,
                  humanReview == nil, location == nil else { throw Problem.badDrop }
            if let t = ticket, t.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) == nil { throw Problem.badDrop }
        }
        guard (text?.isEmpty == false) || !(attachments ?? []).isEmpty || voice != nil || location != nil || feedback != nil else { throw Problem.nothingToSend }
        if general == true, ticket != nil { throw Problem.generalWithTicket }
        if feedback != nil, ticket == nil { throw Problem.feedbackNeedsTicket }
        if let t = team, !t.isValid || ticket == nil || (text?.isEmpty ?? true) { throw Problem.badTeam }
        if let a = attachments {
            if a.count > 10 { throw Problem.tooManyAttachments }
            if a.contains(where: { $0.size > Self.maxBlobBytes || $0.size < 1 }) { throw Problem.attachmentTooBig }
        }
        if let f = feedback {
            if f.verdict == .changes && f.pins.isEmpty { throw Problem.badFeedback }
            for p in f.pins where (p.text?.isEmpty ?? true) && p.voiceBlobId == nil { throw Problem.badFeedback }
            for p in f.pins {
                let a = p.anchor
                let inRange = [a.x, a.y].allSatisfy { $0.map { $0 >= 0 && $0 <= 1 } ?? true }
                switch a.type {
                case .html: if (a.selector == nil && a.quote == nil) || a.page != nil || a.x != nil || a.y != nil { throw Problem.badFeedback }
                case .pdf: if a.page == nil || a.x == nil || a.y == nil { throw Problem.badFeedback }
                case .image: if a.x == nil || a.y == nil { throw Problem.badFeedback }
                }
                if !inRange { throw Problem.badFeedback }
            }
        }
    }
}
extension SendRequest.LoadFile {
    /// Only `name` and `at`, nothing else (contract vector load-file-with-a-path): a path is refused, not dropped.
    init(from decoder: Decoder) throws {
        struct AnyKey: CodingKey {
            let stringValue: String; var intValue: Int? { nil }
            init?(stringValue: String) { self.stringValue = stringValue }
            init?(intValue: Int) { nil }
        }
        let known: Set<String> = ["name", "at"]
        if let extra = try decoder.container(keyedBy: AnyKey.self).allKeys.first(where: { !known.contains($0.stringValue) }) {
            throw DecodingError.dataCorrupted(.init(codingPath: decoder.codingPath + [extra], debugDescription: "load_file takes only name and at"))
        }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(name: try c.decode(String.self, forKey: .name), at: try c.decodeIfPresent(String.self, forKey: .at))
    }
}
/// `POST /v1/phone/answer`.
struct AnswerRequest: Codable, Sendable, Equatable {
    let questionMessageId: String; let answer: String; let clientId: String
    /// Review stack swipe (phone-api.schema.json answer_request.verdict). `answer` stays the plain summary line.
    var verdict: ReviewVerdict? = nil
    /// Discard (phone-api.schema.json answer_request.discard, ORCH-3336): true closes the question without an answer;
    /// `answer` is then the plain line "Discarded" for old readers. nil on every other answer (not sent).
    var discard: Bool? = nil
    /// The phone's signature over the answer (ORCH-1204), only for a question that came signed; nil = unsigned.
    var envelope: SignedEnvelope? = nil
}
