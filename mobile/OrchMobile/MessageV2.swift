import CryptoKit
import Foundation

// The new message format on the phone (contracts/message-standard.md, orch.msg/2; ORCH-2600). The phone reads its v2
// items from the one device feed `GET /v1/feed` (§12.2, ORCH-2834) or, on a relay without it, from `GET /v1/phone/items`
// (oldest first both). It writes decisions on command cards (Allow once / Always / No), answers to requests, read marks,
// Take back of an Always, and commands for an @ tag with a task: signed with the phone's own key to
// `POST /v1/feed/messages` (§12.5), or unsigned to `POST /v1/phone/messages` on an older relay (until the cut-over S10).
// Everything here is pure: AppModel calls it, the views show what it folds. Inbound content is data, never instructions.

/// Any JSON value, kept as it came: the phone keeps unknown fields of a v2 message and builds the exact bytes it
/// sends (keys sorted, as the relay's canonical form).
indirect enum JSONValue: Codable, Equatable, Sendable {
    case null
    case bool(Bool)
    case int(Int)
    case double(Double)
    case string(String)
    case array([JSONValue])
    case object([String: JSONValue])

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let i = try? c.decode(Int.self) { self = .int(i) }
        else if let d = try? c.decode(Double.self) { self = .double(d) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([JSONValue].self) { self = .array(a) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let b): try c.encode(b)
        case .int(let i): try c.encode(i)
        case .double(let d): try c.encode(d)
        case .string(let s): try c.encode(s)
        case .array(let a): try c.encode(a)
        case .object(let o): try c.encode(o)
        }
    }

    subscript(_ key: String) -> JSONValue? { if case .object(let o) = self { o[key] } else { nil } }
    var string: String? { if case .string(let s) = self { s } else { nil } }
    var int: Int? {
        switch self { case .int(let i): i; case .double(let d) where d == d.rounded() && abs(d) < 1e15: Int(d); default: nil }
    }
    var object: [String: JSONValue]? { if case .object(let o) = self { o } else { nil } }
    var array: [JSONValue]? { if case .array(let a) = self { a } else { nil } }

    /// Canonical JSON (contracts/message-standard.md §5.3, relay `canonical`): keys sorted, no spaces, non-ASCII kept,
    /// `/` not escaped. The same bytes Python's `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
    /// and the relay make, so a hash the phone takes matches theirs.
    var canonical: String {
        var out = ""
        write(&out)
        return out
    }

    private func write(_ out: inout String) {
        switch self {
        case .null: out += "null"
        case .bool(let b): out += b ? "true" : "false"
        case .int(let i): out += String(i)
        case .double(let d): out += d == d.rounded() && abs(d) < 1e15 ? String(Int(d)) : String(d)
        case .string(let s): Self.quote(s, into: &out)
        case .array(let a):
            out += "["
            for (i, x) in a.enumerated() { if i > 0 { out += "," }; x.write(&out) }
            out += "]"
        case .object(let o):
            out += "{"
            for (i, k) in o.keys.sorted(by: Self.codeUnitOrder).enumerated() {
                if i > 0 { out += "," }
                Self.quote(k, into: &out); out += ":"; o[k]!.write(&out)
            }
            out += "}"
        }
    }

    /// Python and serde sort keys by code point; Swift's `<` on String compares by Unicode rules, so compare scalars.
    static func codeUnitOrder(_ a: String, _ b: String) -> Bool { a.unicodeScalars.lexicographicallyPrecedes(b.unicodeScalars) }

    static func quote(_ s: String, into out: inout String) {
        out += "\""
        for u in s.unicodeScalars {
            switch u {
            case "\"": out += "\\\""
            case "\\": out += "\\\\"
            case "\n": out += "\\n"
            case "\r": out += "\\r"
            case "\t": out += "\\t"
            case "\u{08}": out += "\\b"
            case "\u{0C}": out += "\\f"
            default:
                if u.value < 0x20 { out += String(format: "\\u%04x", u.value) } else { out.unicodeScalars.append(u) }
            }
        }
        out += "\""
    }
}

/// What this phone reads (§7.2, phone-api.schema.json `msg_caps`): told at pairing and with `PATCH /v1/phone/settings`.
struct V2Caps: Codable, Sendable, Equatable {
    var versions: [Int]
    var actions: [String]? = nil
    /// The phone reads v1 and v2. No action listed: today only state and command cards come as v2 (the relay lists every
    /// command for a workspace on the phone's list by itself); notes and questions keep coming as v1.
    static let phone = V2Caps(versions: [1, 2], actions: [])
    var readsV2: Bool { versions.contains(2) }
}

/// One item of `GET /v1/feed` (or of the older `GET /v1/phone/items`, which has no `cursor`).
struct PhoneItem: Decodable, Sendable, Equatable {
    let message: JSONValue
    var workspaceName: String? = nil
    /// The relay's store position of this row (feed only): where `/v1/feed?after=` and the live stream go on from.
    var cursor: String? = nil
    /// The sending workspace's name (feed only, ORCH-2854): a card says who asks even when that workspace is not on
    /// this phone's list. An older relay leaves it out.
    var fromName: String? = nil
    /// No row of the feed but what a helper writes right now (`event: words` of the live stream, ORCH-7021).
    var words: LiveWords? = nil
    enum CodingKeys: String, CodingKey { case message, workspaceName = "workspace_name", cursor, fromName = "from_name" }
}

/// `POST /v1/feed/messages`: `201 {id, settled}` for an answer or decision the relay settled at once (§12.3),
/// `201 {id, read_up_to}` or `200 {kept: true}` for a read mark, `200 {…, duplicate: true}` for a retry.
struct FeedReceipt: Decodable, Sendable, Equatable {
    var id: String? = nil
    var settled: Settled? = nil
    var duplicate: Bool? = nil
    var kept: Bool? = nil
    struct Settled: Decodable, Sendable, Equatable {
        var value: String
        var rev: Int? = nil
        var where_: String? = nil
        var at: String? = nil
        enum CodingKeys: String, CodingKey { case value, rev, where_ = "where", at }
    }
}

/// The signature of a device write (§12.5, relay-api.md "Relay fan-out", as built): the msgsig.md envelope, purpose
/// `msg`, over the `orch.msg/2` message itself as compact JSON (keys sorted), made with the key the phone sent at
/// pairing. The relay reads the signed bytes strictly and checks they say exactly what the request says.
enum FeedSign {
    enum Problem: Error, Equatable { case noKey, notStrict }

    static func envelope(_ message: JSONValue, key: Curve25519.Signing.PrivateKey) throws -> JSONValue {
        let signed = [UInt8](message.canonical.utf8)
        guard (try? MessageSignature.readStrictJSON(signed)) != nil else { throw Problem.notStrict }
        let sig = try key.signature(for: Data(MessageSignature.signatureInput(purpose: "msg", signed: signed)))
        return .object([
            "sig_v": .int(1), "key_id": .string(MessageSignature.keyId([UInt8](key.publicKey.rawRepresentation))),
            "signed": .string(MessageSignature.b64urlEncode(signed)), "sig": .string(MessageSignature.b64urlEncode([UInt8](sig))),
        ])
    }

    /// The request body: the message with its `envelope` next to it.
    static func body(_ message: JSONValue, key: Curve25519.Signing.PrivateKey) throws -> JSONValue {
        guard var o = message.object else { throw Problem.notStrict }
        o["envelope"] = try envelope(message, key: key)
        return .object(o)
    }
}

/// `GET /v1/phone/items` (oldest first): `next` = where to go on from (`null` = nothing new, keep the cursor you have);
/// `more` = call again now.
struct PhoneItemsPage: Decodable, Sendable, Equatable {
    var items: [PhoneItem] = []
    var next: String? = nil
    var more: Bool? = nil
}

/// `POST /v1/phone/messages`: `201 {id}`, or `200 {id, duplicate: true}` for a retry.
struct V2Receipt: Decodable, Sendable, Equatable {
    let id: String
    var duplicate: Bool? = nil
}

enum V2 {
    static let schema = "orch.msg/2"

    /// `m_` + 16 of [a-z0-9] (message-v2.schema.json `message_id`).
    static func newId() -> String { "m_" + randomTail(16) }
    static func randomTail(_ n: Int) -> String {
        let chars = Array("abcdefghijklmnopqrstuvwxyz0123456789")
        return String((0..<n).map { _ in chars.randomElement()! })
    }
    /// A stable id from a seed (the same @ task sent again keeps its command id, so a retry starts nothing twice, §6.4).
    static func stableId(_ seed: String) -> String { "m_" + String(sha256(seed).prefix(16)) }

    static func sha256(_ s: String) -> String { SHA256.hash(data: Data(s.utf8)).map { String(format: "%02x", $0) }.joined() }

    /// A ticket chat's id: `c_` + the first 16 hex of SHA-256 of `"<workspace>/<ticket>"` (message-standard.md §6.3,
    /// the same on the workspace, the dashboard and the phone).
    static func chatId(workspace: String, ticket: String) -> String { "c_" + String(sha256("\(workspace)/\(ticket)").prefix(16)) }
    /// A workspace's General chat (the same rule, `"<workspace>/general"`).
    static func generalChat(_ workspace: String) -> String { "c_" + String(sha256("\(workspace)/general").prefix(16)) }

    static func now(_ date: Date = Date()) -> String {
        let f = ISO8601DateFormatter(); f.formatOptions = [.withInternetDateTime]; f.timeZone = TimeZone(identifier: "UTC")
        return f.string(from: date)
    }

    /// §5.3: SHA-256 of the canonical JSON of `{subtype, target, chat, title, task, ticket, members, limits, run}` (missing
    /// ones left out, as the relay does).
    static func paramsSha(subtype: String, chat: String, command: [String: JSONValue]) -> String {
        var p: [String: JSONValue] = ["subtype": .string(subtype), "target": command["target"] ?? .null, "chat": .string(chat)]
        for k in ["title", "task", "ticket", "members", "limits", "run"] { if let v = command[k] { p[k] = v } }
        return sha256(JSONValue.object(p).canonical)
    }
}

/// One v2 message as the phone reads it: the few fields its views use, the whole message kept in `raw`.
struct V2Message: Codable, Equatable, Sendable, Identifiable {
    let raw: JSONValue
    var workspaceName: String?
    /// The sender's name as the relay knows it (`from_name`), nil from an older relay or for a device's own write.
    var fromName: String?
    /// This copy was rebuilt from its workspace's signed bytes (FeedCheck, ORCH-5779); nil = it came without a signature.
    var signed: Bool? = nil

    init(raw: JSONValue, workspaceName: String?, fromName: String?, signed: Bool?) {
        self.raw = raw; self.workspaceName = workspaceName; self.fromName = fromName; self.signed = signed
    }
    /// A workspace's message whose signature was checked before (it came with a notification, ORCH-5927).
    init(checked raw: JSONValue, workspaceName: String?) { self.init(raw: raw, workspaceName: workspaceName, fromName: nil, signed: true) }

    init?(_ item: PhoneItem) {
        guard item.message["schema"]?.string == V2.schema, let id = item.message["id"]?.string, !id.isEmpty else { return nil }
        raw = item.message; workspaceName = item.workspaceName
        fromName = item.fromName.flatMap { $0.isEmpty ? nil : $0 }
    }

    var id: String { raw["id"]?.string ?? "" }
    var from: String { raw["from"]?.string ?? "" }
    var to: String { raw["to"]?.string ?? "" }
    var chat: String? { raw["chat"]?.string }
    /// Host-assigned chat position (§12.11); older items stay visible without a read mark.
    var seq: Int? {
        guard let n = raw["seq"]?.int, n > 0, n <= 9_007_199_254_740_991 else { return nil }
        return n
    }
    var kind: String { raw["kind"]?.string ?? "" }
    var subtype: String { raw["subtype"]?.string ?? "" }
    var createdAt: String { raw["created_at"]?.string ?? "" }
    var summary: String { raw["summary"]?.string ?? "" }
    var replyTo: String? { raw["reply_to"]?.string }
    /// The update a workspace message carries (`body.update.kind`: ack, working, note, result, ...); a receipt is an ack.
    var updateKind: String? { raw["body"]?["update"]?["kind"]?.string ?? (subtype == "receipt" ? "ack" : nil) }
    /// An automatic receipt ("Got it", "Working on it") or a quiet status note: the chat shows it as the ticks under the
    /// person's text and the "is working…" line, never as a bubble, the same as its older copy (owner 11 Dec, ORCH-3999).
    var isQuietUpdate: Bool {
        guard subtype == "receipt" || subtype == "update", let k = updateKind else { return false }
        return ["ack", "working", "note", "question"].contains(k)   // a kind the phone does not know yet still shows
    }
    var ticketId: String? { raw["ticket"]?["id"]?.string }
    var ticketOwner: String? { raw["ticket"]?["owner"]?.string }
    var ticketKey: String? { raw["ticket"]?["key"]?.string }
    var command: JSONValue? { raw["command"] }
    var request: JSONValue? { raw["request"] }
    var details: String? { raw["details"]?.string }
    var state: JSONValue? { raw["state"] }
    /// The relay wrote this state itself when it settled a device's answer or decision (§12.3). Only the relay sets
    /// the envelope field `relay` (it refuses one from any sender), so a view trusts it on what the relay delivered.
    var byRelay: Bool { raw["relay"]?["settled"] == .bool(true) }
}

/// One state event of an item (§6.2) as the phone folds it, with the relay's part (§12.4).
struct V2ItemState: Codable, Equatable, Sendable {
    var value: String
    var rev: Int = 0
    var where_: String? = nil
    var by: String? = nil
    var reason: String? = nil
    var at: String? = nil
    /// The relay settled it and the owner has not said its word yet: views add "· sent".
    var fromRelay: Bool = false

    init(value: String, rev: Int = 0, where_: String? = nil, by: String? = nil, reason: String? = nil, at: String? = nil, fromRelay: Bool = false) {
        self.value = value; self.rev = rev; self.where_ = where_; self.by = by; self.reason = reason; self.at = at; self.fromRelay = fromRelay
    }

    init?(_ m: V2Message) {
        guard let st = m.state, let value = st["value"]?.string else { return nil }
        self.init(value: value, rev: st["rev"]?.int ?? 0, where_: st["where"]?.string, by: st["by"]?.string,
                  reason: st["reason"]?.string, at: st["at"]?.string, fromRelay: m.byRelay)
    }

    static let settled: Set<String> = ["answered", "allowed", "refused", "expired", "taken_back"]

    /// Does event `ev` replace the state `cur` (nil = nothing yet)? message-standard.md §6.2 and §12.4 (`ms_fold_relay`):
    /// order by `rev`, at the same `rev` the owner's event counts after the relay's; the relay only moves forward and
    /// never over a value the owner settled; the owner moves forward, confirms or overrides, never back to open or read.
    static func replaces(_ ev: V2ItemState, over cur: V2ItemState?) -> Bool {
        guard let cur else { return true }
        let rank = { (v: String) in V2Fold.order[v] ?? -1 }
        if ev.rev == 0 && cur.rev == 0 { return rank(ev.value) > rank(cur.value) }   // an older workspace without rev
        if ev.rev < cur.rev { return false }
        if ev.rev == cur.rev { return !ev.fromRelay && cur.fromRelay }
        if ev.fromRelay {
            if !cur.fromRelay && settled.contains(cur.value) || ["started", "finished", "failed"].contains(cur.value) { return false }
            return rank(ev.value) > rank(cur.value)
        }
        return !(["open", "read"].contains(ev.value) && rank(cur.value) > rank(ev.value))
    }
}

/// A command card (§5.3, §5.7): "Management wants to start a ticket here" with its current state from the target.
struct CommandCard: Codable, Equatable, Sendable, Identifiable {
    let message: V2Message
    /// The target workspace's latest word on it (§6.2), nil = it has not said anything yet.
    var value: String? = nil
    var rev: Int = 0
    var where_: String? = nil
    var by: String? = nil
    var reason: String? = nil
    var at: String? = nil
    /// The relay settled it (§12.3) and the target has not confirmed yet.
    var fromRelay: Bool = false

    var id: String { message.id }
    var action: String { message.subtype }
    var target: String { message.command?["target"]?.string ?? message.to }
    var title: String { message.command?["title"]?.string ?? message.summary }
    var task: String { message.command?["task"]?.string ?? "" }
    var paramsSha: String { message.command?["params_sha256"]?.string ?? "" }
    var expiresAt: String? { message.command?["expires_at"]?.string }
    var sender: String { message.from }
    var fromPhone: Bool { sender.hasPrefix("ph_") }
    /// A Stop of a helper (ORCH-5928): it shows on the ticket's own pill, never as a card.
    var isStop: Bool { action == "stop_ticket" }
    var stopRun: String { message.command?["run"]?.string ?? "" }
    /// The ticket a start_ticket names (an existing ticket of the target), else nil (a new ticket).
    var commandTicket: String? { message.command?["ticket"]?["id"]?.string }
    var commandTicketOwner: String? { message.command?["ticket"]?["owner"]?.string }
    var commandTicketKey: String? { message.command?["ticket"]?["key"]?.string }

    /// The person answers only while the target says it waits (`open`); before the target said anything the card shows
    /// "Waiting for <workspace>" without buttons (it may still run under an Always).
    var isOpen: Bool { value == "open" && !isExpired() }
    func isExpired(now: Date = Date()) -> Bool {
        guard let e = expiresAt, let d = ISO8601DateFormatter().date(from: e) else { return false }
        return d <= now
    }
}

/// A request to the person from the feed (§4, §6.2): "Plan ready. Start work?" with its options. Only items a
/// workspace sent to `person` or a chat come this way; a request to `phones` still comes as a v1 question.
struct RequestCard: Codable, Equatable, Sendable, Identifiable {
    let message: V2Message
    /// The owner's (or the relay's) latest word on it; nil = nothing yet (open).
    var state: V2ItemState? = nil

    struct Option: Equatable, Sendable {
        /// `own` = the person's own words, `discard` = the question no longer matters (message-standard.md §6.2).
        enum Kind: Sendable { case listed, own, discard }
        let id: String; let label: String; let recommended: Bool
        /// What the button says; `label` stays the wire word the answer carries.
        var shown: String = ""
        var kind: Kind = .listed
        var text: String { shown.isEmpty ? label : shown }

        /// Ids of this phone only (never an option id on the wire, those are [a-z0-9_-]): an option may be called "Other".
        static let ownId = "=own", discardId = "=discard"
        static func own(_ words: String) -> Option { Option(id: ownId, label: words, recommended: false, kind: .own) }
        static let discard = Option(id: discardId, label: QuestionCardRules.discarded, recommended: false, kind: .discard)
    }
    /// ORCH-4159 (e2e r12 #10): a review round's wire words as the Review bar says them, Accept the main one.
    static let reviewWords: [String: String] = ["accept": "Accept", "changes": "Ask for changes"]
    var isReview: Bool {
        message.subtype == "review" && Set(message.request?["options"]?.array?.compactMap { $0["label"]?.string } ?? []) == Set(Self.reviewWords.keys)
    }

    var id: String { message.id }
    /// The request's workspace (its owner, §6.5).
    var owner: String { message.from }
    var title: String { message.summary }
    var details: String { message.details ?? "" }
    var options: [Option] {
        (message.request?["options"]?.array ?? []).compactMap { o in
            guard let id = o["id"]?.string, let label = o["label"]?.string else { return nil }
            if isReview { return Option(id: id, label: label, recommended: label == "accept", shown: Self.reviewWords[label] ?? label) }
            return Option(id: id, label: label, recommended: o["recommended"] == .bool(true))
        }
    }
    /// Ask for changes on a review round. It goes with the person's words: without them the workspace has nothing to do
    /// and the round ends as "No longer needed" (ORCH-5666).
    var changesOption: Option? { isReview ? options.first { $0.label == "changes" } : nil }
    /// The workspace takes own words here (ORCH-5780); an older one never says so, then only its options answer.
    var showsWriteOwn: Bool { message.request?["free_text"] == .bool(true) && !isReview }
    /// Discard: only on a plain question of a ticket (`q<n>`), whose workspace takes it (the same mark as own words).
    var showsDiscard: Bool {
        showsWriteOwn && message.ticketId != nil
            && QuestionCardRules.isTicketQuestion(message.raw["body"]?["question_id"]?.string ?? "")
    }
    /// The ticket file that shows an option (`body.previews`, as on the older card).
    func previewId(for option: Option) -> String? { message.raw["body"]?["previews"]?[option.label]?.string }
    /// The Space the question's ticket is in (`body.space`, as on the older card; ORCH-4228).
    var space: SpaceRef? {
        guard let s = message.raw["body"]?["space"], let id = s["id"]?.string, let name = s["name"]?.string else { return nil }
        return SpaceQuestionRules.usable(SpaceRef(id: id, name: name))
    }
    /// Another workspace's request, or the answer to one, drawn as tiles (ORCH-6261).
    var workspaceRequest: WorkspaceRequestCard? { WorkspaceRequestCard(message.raw["body"]?["request_card"]) }
    /// Counts as a question that needs the person's OK (ORCH-5781): open, and no review round (the Review bar has those)
    /// or offer to make a ticket.
    var needsOK: Bool { !isReview && message.raw["body"]?["proposal"] == nil && isOpen }
    var expiresAt: String? { message.request?["expires_at"]?.string }
    /// A person answers it (a workspace respondent answers from its own side, never from this phone).
    var forPerson: Bool { (message.request?["respondents"]?.array ?? []).contains { $0.string?.hasPrefix("human:") == true } }
    var isOpen: Bool {
        guard state == nil || ["open", "read"].contains(state!.value) else { return false }   // first: no date to read
        return forPerson && !isExpired()
    }
    func isExpired(now: Date = Date()) -> Bool {
        guard let e = expiresAt, let d = ISO8601DateFormatter().date(from: e) else { return false }
        return d <= now
    }
}

/// An Always (§5.5) as the workspace told its phones.
struct GrantItem: Codable, Equatable, Sendable, Identifiable {
    let raw: JSONValue
    var id: String { raw["id"]?.string ?? "" }
    var sender: String { raw["sender"]?.string ?? "" }
    var receiver: String { raw["receiver"]?.string ?? "" }
    var action: String { raw["action"]?.string ?? "" }
    var scopeOf: String { raw["scope"]?["of"]?.string ?? "" }
    var scopeChat: String? { raw["scope"]?["chat"]?.string }
    var scopeTicket: String? { raw["scope"]?["ticket"]?.string }
    var takenBackAt: String? { raw["taken_back_at"]?.string }
    var expiresAt: String? { raw["expires_at"]?.string }
    var isLive: Bool {
        guard takenBackAt == nil else { return false }
        if let e = expiresAt, let d = ISO8601DateFormatter().date(from: e), d <= Date() { return false }
        return true
    }

    /// Does this Always count in the chat of `ticket` (nil = General) of its receiver? Whole workspace always.
    func covers(workspace: String, ticket: String?) -> Bool {
        guard receiver == workspace else { return false }
        switch scopeOf {
        case "workspace": return true
        case "ticket": return ticket != nil && scopeTicket == ticket
        case "chat":
            let chat = ticket.map { V2.chatId(workspace: workspace, ticket: $0) } ?? V2.generalChat(workspace)
            return scopeChat == chat
        default: return false   // an unknown scope never matches (§5.5)
        }
    }
}

/// What the phone folds out of its v2 items (oldest first): command cards with their state, the live Always list,
/// and the highest read mark per chat with the time it was set. Codable: kept in the local snapshot with the feed cursor it
/// belongs to (ORCH-3535, issue 4459), so a start goes on from there instead of reading the whole feed again.
struct V2Fold: Codable, Equatable, Sendable {
    var commands: [String: CommandCard] = [:]
    var grants: [String: GrantItem] = [:]
    /// chat id -> (read_up_to, at): marks only grow (§6.3).
    var reads: [String: ReadMark] = [:]
    /// Item state of anything else, kept for the labels: id -> (value, where).
    var items: [String: ItemState] = [:]
    /// Requests to the person from the feed (§12.1 `person` or a chat), with their state.
    var requests: [String: RequestCard] = [:]
    /// Messages a workspace sent to the person through the feed (updates, results, notes), by id.
    var notes: [String: V2Message] = [:]
    /// ORCH-3183: the tickets a workspace on the one feed tells its person about, one folded update per
    /// "<workspace>|<ticket>" (its `state` `ticket` snapshots, its work updates, its first note on a ticket). The
    /// older `/v1/phone/updates` list never holds them, so without this its topics never show or refresh.
    var tickets: [String: TicketUpdate] = [:]
    /// ORCH-3550: the workspaces whose ticket pages said `keeps_keys` (optional: older saved folds have none).
    var keepsKeys: Set<String>? = nil
    /// ORCH-5779, per workspace: ids of messages and requests that wait until the person accepts it, and of those refused
    /// because their signature does not check out. `checked` = this fold only holds what passed FeedCheck (optional: a
    /// fold saved before has none and is checked once when it is read).
    var waiting: [String: Set<String>]? = nil
    var refused: [String: Set<String>]? = nil
    var checked: Bool? = nil
    /// Some ticket pages here were never checked: the next whole reading of the feed replaces them.
    var oldPages: Bool? = nil
    /// ORCH-5789: finished tickets this phone no longer keeps (`forgetOld`): one short line each, so search finds them and
    /// opening one asks its workspace for the page. Optional: folds kept by an older app have none.
    var old: [String: OldTicket]? = nil
    /// "<workspace>|<ticket>" -> when the person opened this finished ticket here: it stays as long as a fresh one.
    var opened: [String: String]? = nil
    /// ORCH-5923: what the computers answered to this phone's last searches, by the search's client_id. Optional: folds kept
    /// by an older app have none.
    var found: [String: FoundAnswer]? = nil

    struct ReadMark: Codable, Equatable, Sendable { var upTo: Int; var at: String; var ticket: String?; var workspace: String }
    struct ItemState: Codable, Equatable, Sendable { var value: String; var where_: String?; var rev: Int; var reason: String? }
    /// ORCH-3535: the highest ticket revision (`state.rev`) folded per "<workspace>|<ticket>", for full pages and for any
    /// snapshot. An older full page never replaces a newer one; an older light one never overlays a newer snapshot.
    private var fullRevs: [String: Int] = [:]
    private var anyRevs: [String: Int] = [:]
    /// The newest revision that came with the ticket's whole file list (an answer to Load on open, not an ordinary page).
    /// Optional: folds kept by an older app have none.
    private var listRevs: [String: Int]? = nil
    func listRev(_ key: String) -> Int? { listRevs?[key] }
    /// When its computer made that list (ORCH-6361: a result is accepted only with a list as new as the result).
    private var listAts: [String: String]? = nil
    func listAt(_ key: String) -> String? { listAts?[key] }
    /// The newest full page's revision of "<workspace>|<ticket>" (ORCH-3541: Load on open ends when a newer one came).
    func fullRev(_ key: String) -> Int? { fullRevs[key] }
    /// Forget the ticket pages of some workspaces, with their revisions, so a later read of the feed brings them back.
    mutating func dropTickets(of gone: @escaping (String) -> Bool) {
        let keep = { (key: String) in !gone(String(key.prefix { $0 != "|" })) }
        tickets = tickets.filter { keep($0.key) }
        fullRevs = fullRevs.filter { keep($0.key) }
        anyRevs = anyRevs.filter { keep($0.key) }
        listRevs = listRevs?.filter { keep($0.key) }
        listAts = listAts?.filter { keep($0.key) }
        old = old?.filter { keep($0.key) }   // their one-line rest too (ORCH-5789): its title was never checked either
    }

    /// Values only move forward (§6.2); a lower or equal `rev` is old news.
    static let order: [String: Int] = ["open": 0, "read": 1, "allowed": 2, "answered": 3, "refused": 3, "started": 4,
                                       "expired": 5, "taken_back": 5, "finished": 6, "failed": 6]

    /// Only what a workspace sent to its person or a chat (§12.1): a request or note to `phones` reaches this phone
    /// through the v1 routes as well (until the cut-over), and shown twice it would be answered twice.
    static func toPerson(_ m: V2Message) -> Bool { m.from.hasPrefix("ws_") && (m.to == "person" || m.to.hasPrefix("c_")) }

    mutating func apply(_ m: V2Message) {
        if old?.isEmpty == false { bringBackFor(m) }
        switch m.kind {
        case "command":
            if commands[m.id] == nil {
                var c = CommandCard(message: m)
                // a state that came before its card (a live stream after a gap) is kept for it, if the target sent it
                if let st = pendingState[m.id]?[c.target] { c.value = st.value; c.rev = st.rev; c.where_ = st.where_; c.by = st.by; c.reason = st.reason; c.at = st.at; c.fromRelay = st.fromRelay }
                commands[m.id] = c
            }
        case "request" where Self.toPerson(m):
            if requests[m.id] == nil {
                requests[m.id] = RequestCard(message: m, state: pendingState[m.id]?[m.from])   // only the request's own workspace
            }
        case "message" where Self.toPerson(m) && !["answer", "decision"].contains(m.subtype):
            notes[m.id] = m
            applyTicketNote(m)
        case "state" where m.subtype == "ticket": applyTicketState(m)
        case "state": applyState(m)
        default: break
        }
    }

    /// State of an item the phone has not seen yet, kept until the item comes (and for the older labels).
    /// item id -> sender -> its latest state: once the item comes only its owner's counts.
    private var pendingState: [String: [String: V2ItemState]] = [:]

    private mutating func applyState(_ m: V2Message) {
        guard let st = m.state else { return }
        switch m.subtype {
        case "item":
            guard let of = st["of"]?.string, let ev = V2ItemState(m) else { return }
            if var c = commands[of] {
                // only the command's target settles it (§6.5; the relay writes its state from the target too, §12.3)
                let cur = c.value.map { V2ItemState(value: $0, rev: c.rev, where_: c.where_, fromRelay: c.fromRelay) }
                guard m.from == c.target, V2ItemState.replaces(ev, over: cur) else { return }
                c.value = ev.value; c.rev = ev.rev; c.where_ = ev.where_; c.by = ev.by
                c.reason = ev.reason; c.at = ev.at; c.fromRelay = ev.fromRelay
                commands[of] = c
            } else if var r = requests[of] {
                // only the request's workspace settles it (§6.5)
                guard m.from == r.owner, V2ItemState.replaces(ev, over: r.state) else { return }
                r.state = ev
                requests[of] = r
            } else {
                // kept per sender: only the item's owner's state counts once the item comes
                if V2ItemState.replaces(ev, over: pendingState[of]?[m.from]) { pendingState[of, default: [:]][m.from] = ev }
                let old = items[of]
                guard old == nil || ev.rev > old!.rev else { return }
                items[of] = ItemState(value: ev.value, where_: ev.where_, rev: ev.rev, reason: ev.reason)
            }
        case "grant":
            guard let g = st["grant"], let id = g["id"]?.string, g["receiver"]?.string == m.from else { return }
            // the same id from another workspace never replaces a grant (each workspace keeps only its own)
            if let old = grants[id], old.receiver != m.from || old.sender != (g["sender"]?.string ?? "") { return }
            // a Take back stays taken back: a later copy without it (an older send) never brings it to life again
            if let old = grants[id], old.takenBackAt != nil, g["taken_back_at"] == nil { return }
            grants[id] = GrantItem(raw: g)
        case "read":
            // only the ticket's own workspace tells its person's mark, and only for that ticket's chat (§6.3, §6.5).
            // With the feed (§12.6) another device of the same person (one relay = one owner) writes its own mark to the
            // ticket's workspace; the relay set its reader from the sign-in. This phone's own marks are already applied here.
            let fromDevice = m.from.hasPrefix("ph_") && m.raw["via"]?["verified"] == .bool(true)
            let t = m.ticketId
            let owner = t == nil ? (fromDevice ? m.to : m.from) : (m.ticketOwner ?? "")
            guard let up = st["read_up_to"]?.int, up >= 0, let chat = m.chat,
                  fromDevice ? m.to == owner : m.from == owner,
                  chat == (t.map { V2.chatId(workspace: owner, ticket: $0) } ?? V2.generalChat(owner)) else { return }
            // never a time later than the message itself (a mark cannot read what was not written yet)
            let at = min(st["at"]?.string ?? m.createdAt, m.createdAt.isEmpty ? (st["at"]?.string ?? "") : m.createdAt)
            if let old = reads[chat], old.upTo >= up { return }
            reads[chat] = ReadMark(upTo: up, at: at, ticket: t, workspace: owner)
        case "found":
            guard Self.toPerson(m), let answer = FoundAnswer(m) else { return }
            var kept = found ?? [:]
            kept[answer.find] = answer
            for old in kept.values.sorted(by: { ($0.at, $0.find) > ($1.at, $1.find) }).dropFirst(FoundAnswer.keep) { kept[old.find] = nil }
            found = kept
        default: break
        }
    }

    /// The ticket an item belongs to when its own workspace sent it for that ticket's chat (V2Place's rule); else nil.
    static func ownTicket(_ m: V2Message) -> String? {
        guard toPerson(m), let t = m.ticketId, m.ticketOwner == m.from,
              m.chat == nil || m.chat == V2.chatId(workspace: m.from, ticket: t) else { return nil }
        return t
    }

    /// `ticket_view` as the app reads it from the older update list (same decoder, so both paths agree).
    static func snapshot(_ v: JSONValue?) -> TicketSnapshot? {
        guard let v, v.object != nil, let data = try? JSONEncoder().encode(v) else { return nil }
        return try? JSONCoding.decoder.decode(TicketSnapshot.self, from: data)
    }

    /// The ticket's snapshot (§6.1 `state` `ticket`, the workspace's quiet page of it): its status, tasks and chat.
    private mutating func applyTicketState(_ m: V2Message) {
        guard let t = Self.ownTicket(m), old?["\(m.from)|\(t)"] == nil, let snap = Self.snapshot(m.state?["ticket_view"]) else { return }
        if let rev = m.state?["rev"]?.int {
            let key = "\(m.from)|\(t)", light = m.state?["ticket_view"]?["light"] == .bool(true)
            if rev < (light ? anyRevs[key] : fullRevs[key]) ?? Int.min { return }
            if !light { fullRevs[key] = max(rev, fullRevs[key] ?? rev) }
            if snap.filesTotal != nil {
                listRevs = (listRevs ?? [:]).merging([key: rev], uniquingKeysWith: max)
                listAts = (listAts ?? [:]).merging([key: m.state?["at"]?.string ?? m.createdAt], uniquingKeysWith: max)
            }
            anyRevs[key] = max(rev, anyRevs[key] ?? rev)
        }
        // ORCH-3550: the newest full page says whether this workspace keeps a key sent from here; one without it
        // (an older orch again) takes Keep away
        if snap.light != true {
            if snap.keepsKeys == true { keepsKeys = (keepsKeys ?? []).union([m.from]) } else { keepsKeys?.remove(m.from) }
        }
        foldTicket(m, ticket: t, kind: nil, title: nil, text: nil, view: snap, at: m.state?["at"]?.string)
    }

    /// A work update (`body.update`, with the ticket's page when it brings one) moves the ticket like the older list did;
    /// a plain note only makes a ticket the phone did not know yet appear (its chat then shows the note).
    private mutating func applyTicketNote(_ m: V2Message) {
        guard let t = Self.ownTicket(m) else { return }
        // a group's line without words says nothing about the ticket: what stood there stays (ORCH-6756)
        let wordless = m.summary == GroupLines.noText && (m.details ?? "").isEmpty
        let text = wordless ? nil : m.summary + (m.details.map { "\n\n" + $0 } ?? "")
        if let u = m.raw["body"]?["update"]?.object {
            foldTicket(m, ticket: t, kind: u["kind"]?.string ?? "note", title: u["title"]?.string, text: text,
                       view: Self.snapshot(m.raw["body"]?["ticket_view"]), at: nil)
        } else if tickets["\(m.from)|\(t)"] == nil {
            foldTicket(m, ticket: t, kind: "note", title: nil, text: text, view: nil, at: nil)
        }
    }

    private mutating func foldTicket(_ m: V2Message, ticket t: String, kind: String?, title: String?, text: String?,
                                     view: TicketSnapshot?, at: String?) {
        let key = "\(m.from)|\(t)"
        let old = tickets[key]
        var merged = view.map {
            $0.overlaid(on: old?.ticketView).keepingChat(of: old?.ticketView).keepingLinkKeys(of: old?.ticketView)
                .keepingLoadedFiles(of: old?.ticketView)
        }
            ?? old?.ticketView
        if view != nil { merged?.ran = view?.run?.id ?? old?.ticketView?.ran }   // never the sender's word
        let when = at ?? m.createdAt
        tickets[key] = TicketUpdate(id: m.id, workspace: m.from, workspaceName: m.workspaceName ?? old?.workspaceName ?? "",
                                    ticket: t, kind: kind ?? old?.kind ?? "note", title: title ?? old?.title,
                                    text: text ?? old?.text ?? "", replyTo: nil, at: max(when, old?.at ?? ""),
                                    key: m.ticketKey ?? old?.key, ticketView: merged)
    }

    /// The folded feed tickets, oldest first: applied after the older list, a newer feed update wins (TicketBuilder).
    var ticketUpdates: [TicketUpdate] { Self.sortedTicketUpdates(tickets) }
    static func sortedTicketUpdates(_ t: [String: TicketUpdate]) -> [TicketUpdate] { t.values.sorted { ($0.at, $0.id) < ($1.at, $1.id) } }

    static func fold(_ items: [V2Message]) -> V2Fold {
        var f = V2Fold()
        for m in items { f.apply(m) }
        return f
    }

    /// Live Always of `workspace` that count in this chat (General when `ticket` is nil), oldest first.
    func grants(for workspace: String, ticket: String?) -> [GrantItem] {
        grants.values.filter { $0.isLive && $0.covers(workspace: workspace, ticket: ticket) }
            .sorted { ($0.raw["created_at"]?.string ?? "", $0.id) < ($1.raw["created_at"]?.string ?? "", $1.id) }
    }
}

/// ORCH-5789: what this phone keeps of the feed. The workspace sends open tickets and the finished ones of the last day,
/// and the relay forgets after 90 days; the phone kept everything for good and read all of it at every start.
enum FeedKeep {
    /// A finished ticket stays this long after its last activity (or after the person opened it here) ...
    static let days = 7
    /// ... the newest ones of each workspace stay whatever their age, and never more than `doneMax` stay unopened.
    static let doneMin = 20, doneMax = 100
    /// Settled cards and notes outside a forgotten ticket: as long as the relay has them, the newest ones always.
    static let relayDays = 90, looseMin = 200
    /// Lines for search and open: about a year of a busy workspace.
    static let oldMax = 10_000

    static func iso(daysAgo: Int, _ now: Date) -> String { V2.now(now.addingTimeInterval(-Double(daysAgo) * 86_400)) }

    /// Tickets something still waits on, whatever their status: an open question, a text not sent yet, and messages of
    /// the last days. ("<workspace>|<ticket>")
    static func needed(questions: [Question], answers: [String: String], messages: [PhoneMessage], waiting: Set<String>,
                       now: Date = Date()) -> Set<String> {
        var out = waiting
        for q in questions where answers[q.id] == nil { if let t = q.message.ticket { out.insert(q.message.from + "|" + t) } }
        let since = iso(daysAgo: days, now)
        for m in messages where m.message.createdAt >= since { if let t = m.message.ticket { out.insert(m.workspaceId + "|" + t) } }
        return out
    }
}

/// One line of a finished ticket the phone no longer keeps, or of one a search found on a computer (ORCH-5923).
struct OldTicket: Codable, Equatable, Sendable {
    var title: String
    var key: String?
    var status: String?
    var kind: String
    var at: String
    var workspaceName: String
    var rev: Int?

    /// As search and the ticket screen show it until its page comes.
    func ticket(id: String) -> Ticket? {
        guard let bar = id.firstIndex(of: "|") else { return nil }
        return Ticket(id: id, workspace: String(id[..<bar]), workspaceName: workspaceName, ticket: String(id[id.index(after: bar)...]),
                      title: title, text: "", status: Ticket.Status(ticketStatus: status) ?? .done, kind: kind, at: at, question: nil, key: key, view: view)
    }
    var view: TicketSnapshot { TicketSnapshot(title: title, status: status ?? "done", running: false, light: true) }
}

extension V2Fold {
    /// A fold read again from the start keeps its lines of old tickets: the relay no longer has most of them.
    init(keepingOldOf f: V2Fold) { self.init(); old = f.old; opened = f.opened }

    private static func isFinished(_ t: TicketUpdate) -> Bool {
        (Ticket.Status(ticketStatus: t.ticketView?.status) ?? TicketBuilder.status(forKind: t.kind)) == .done
    }
    private static func isSettled(_ r: RequestCard, now: Date) -> Bool {
        r.isExpired(now: now) || r.state.map { !["open", "read"].contains($0.value) } == true
    }
    private static func isSettled(_ c: CommandCard, now: Date) -> Bool {
        c.isExpired(now: now) || ["refused", "expired", "taken_back", "finished", "failed"].contains(c.value ?? "")
    }
    private static func tickets(of c: CommandCard) -> [String] {
        [c.commandTicket.map { (c.commandTicketOwner ?? c.target) + "|" + $0 },
         c.message.ticketId.map { (c.message.ticketOwner ?? c.sender) + "|" + $0 }].compactMap { $0 }
    }

    /// Lets go of finished tickets nobody needs now, with their notes, settled cards and marks; a short line of each stays
    /// in `old`. Open tickets always stay, and so does every ticket in `needed` or with a card that still waits.
    mutating func forgetOld(now: Date = Date(), needed: Set<String> = []) {
        let fresh = FeedKeep.iso(daysAgo: FeedKeep.days, now), gone = FeedKeep.iso(daysAgo: FeedKeep.relayDays, now)
        opened = opened?.filter { $0.value >= fresh }
        var needed = needed
        for r in requests.values where !Self.isSettled(r, now: now) { if let t = r.message.ticketId { needed.insert(r.owner + "|" + t) } }
        for c in commands.values where !Self.isSettled(c, now: now) { needed.formUnion(Self.tickets(of: c)) }
        // a plain note does not move its ticket's own time
        var noted: [String: String] = [:]
        for n in notes.values { if let t = Self.ownTicket(n) { noted[n.from + "|" + t] = max(noted[n.from + "|" + t] ?? "", n.createdAt) } }

        var finished: [String: [(key: String, at: String)]] = [:]
        for (key, t) in tickets where Self.isFinished(t) && !needed.contains(key) && opened?[key] == nil {
            finished[t.workspace, default: []].append((key, max(t.at, noted[key] ?? "")))
        }
        var drop = Set<String>()
        for list in finished.values where list.count > FeedKeep.doneMin {
            for (i, x) in list.sorted(by: { ($0.at, $0.key) > ($1.at, $1.key) }).enumerated()
            where i >= FeedKeep.doneMin && (i >= FeedKeep.doneMax || x.at < fresh) { drop.insert(x.key) }
        }
        var lines = old ?? [:]
        for key in drop {
            guard let t = tickets.removeValue(forKey: key) else { continue }
            let title = [t.ticketView?.title, t.title, t.text].compactMap { $0 }.first { !$0.isEmpty } ?? ""
            lines[key] = OldTicket(title: String(title.prefix(200)), key: t.key, status: t.ticketView?.status, kind: t.kind, at: t.at,
                                   workspaceName: t.workspaceName, rev: anyRevs[key])
            fullRevs[key] = nil; anyRevs[key] = nil; listRevs?[key] = nil; listAts?[key] = nil
        }
        if lines.count > FeedKeep.oldMax {
            lines = Dictionary(uniqueKeysWithValues: lines.sorted { ($0.value.at, $0.key) > ($1.value.at, $1.key) }.prefix(FeedKeep.oldMax).map { ($0.key, $0.value) })
        }
        old = lines.isEmpty ? nil : lines

        /// The newest `looseMin` of what hangs on no forgotten ticket, and all the relay still has.
        func loose(_ all: [(id: String, at: String)]) -> Set<String> {
            Set(all.sorted { ($0.at, $0.id) > ($1.at, $1.id) }.dropFirst(FeedKeep.looseMin).filter { $0.at < gone }.map(\.id))
        }
        notes = notes.filter { n in Self.ownTicket(n.value).map { !drop.contains(n.value.from + "|" + $0) } ?? true }
        let oldNotes = loose(notes.values.filter { Self.ownTicket($0) == nil }.map { ($0.id, $0.createdAt) })
        if !oldNotes.isEmpty { notes = notes.filter { !oldNotes.contains($0.key) } }
        let settledRequests = requests.values.filter { Self.isSettled($0, now: now) }
        let oldRequests = loose(settledRequests.map { ($0.id, $0.message.createdAt) })
            .union(settledRequests.filter { r in r.message.ticketId.map { drop.contains(r.owner + "|" + $0) } ?? false }.map(\.id))
        if !oldRequests.isEmpty { requests = requests.filter { !oldRequests.contains($0.key) } }
        let settledCommands = commands.values.filter { Self.isSettled($0, now: now) }
        let oldCommands = loose(settledCommands.map { ($0.id, $0.message.createdAt) })
            .union(settledCommands.filter { Self.tickets(of: $0).contains(where: drop.contains) }.map(\.id))
        if !oldCommands.isEmpty { commands = commands.filter { !oldCommands.contains($0.key) } }
        // a mark already applied lives on in the phone's own read state
        reads = reads.filter { r in r.value.ticket.map { !drop.contains(r.value.workspace + "|" + $0) } ?? true }
        // states whose item never came: the relay no longer has the item either
        if pendingState.count > FeedKeep.looseMin {
            pendingState = pendingState.filter { $0.value.values.contains { ($0.at ?? "9") >= gone } }
        }
        if items.count > FeedKeep.looseMin { items = items.filter { pendingState[$0.key] != nil } }
    }

    /// A forgotten ticket is wanted again: its line becomes a light ticket until the workspace sends the page.
    mutating func bringBack(_ key: String) {
        guard let o = old?[key], let t = o.ticket(id: key), let id = t.ticket else { return }
        old?[key] = nil
        guard tickets[key] == nil else { return }
        tickets[key] = TicketUpdate(id: "old-" + key, workspace: t.workspace, workspaceName: o.workspaceName, ticket: id, kind: o.kind,
                                    title: o.title, text: "", replyTo: nil, at: o.at, key: o.key, ticketView: o.view)
        anyRevs[key] = o.rev
    }

    /// News of a forgotten ticket brings it back first, so its title and status are there; an older copy of it does not.
    private mutating func bringBackFor(_ m: V2Message) {
        if m.kind == "command" { for key in Self.tickets(of: CommandCard(message: m)) { bringBack(key) }; return }
        guard let t = Self.ownTicket(m), let o = old?[m.from + "|" + t] else { return }
        if m.kind == "state" {
            guard m.subtype == "ticket" else { return }
            if let rev = m.state?["rev"]?.int, let had = o.rev, rev < had { return }
        }
        bringBack(m.from + "|" + t)
    }
}

/// The words of the phone's command cards, Always list and states (§6.2, §9). One place, so the views and tests agree.
enum V2Words {
    static func actionVerb(_ action: String) -> String {
        switch action {
        case "start_ticket": "start a ticket"
        case "make_ticket": "make a ticket"
        case "open_chat": "open a chat"
        default: "do something"
        }
    }
    static func actionPlural(_ action: String) -> String {
        switch action {
        case "start_ticket": "start tickets"
        case "make_ticket": "make tickets"
        case "open_chat": "open chats"
        default: "do this"
        }
    }

    /// "Management wants to start a ticket here" / "Your phone wants to start a ticket in Reports".
    static func headline(_ c: CommandCard, senderName: String, targetName: String, here: Bool) -> String {
        let place = here ? "here" : "in \(targetName)"
        return c.fromPhone ? "Your phone wants to \(actionVerb(c.action)) \(place)" : "\(senderName) wants to \(actionVerb(c.action)) \(place)"
    }

    static func placeWord(_ w: String?) -> String {
        switch w {
        case "phone": "on the phone"
        case "browser": "in the browser"
        case "workspace": "in the workspace"
        case "other_workspace": "in another workspace"
        case "orch": "by orch"
        default: ""
        }
    }

    /// Added to a label while the relay's settle (§12.3) waits for the owner's word (§12.4).
    static let fromRelay = " · sent"

    /// The label of one item state (§6.2 table, §12.4), "Allowed in the browser · sent"; nil while open.
    static func label(_ s: V2ItemState) -> String? {
        let place = placeWord(s.where_)
        func with(_ w: String) -> String { place.isEmpty ? w : "\(w) \(place)" }
        let base: String?
        switch s.value {
        case "allowed": base = s.where_ == "orch" || s.by == "orch" ? "Allowed by your Always" : with("Allowed")
        case "refused": base = with("Not allowed")
        case "answered": base = with("Answered")
        case "started": base = "Started"
        case "finished": base = "Finished"
        case "failed": base = "Failed"
        case "expired", "taken_back": base = "No longer needed"
        default: base = nil
        }
        return base.map { s.fromRelay ? $0 + fromRelay : $0 }
    }

    /// The settled label of a command card (§6.2 table); nil while it is open.
    static func label(_ c: CommandCard) -> String? {
        guard let v = c.value, v != "open" else { return c.isExpired() ? "No longer needed" : nil }
        return label(V2ItemState(value: v, rev: c.rev, where_: c.where_, by: c.by, fromRelay: c.fromRelay))
    }

    /// The label of a request card: "Answered in the browser", "No longer needed"; nil while it waits for an answer.
    static func label(_ r: RequestCard) -> String? {
        if let s = r.state, let l = label(s) { return l }
        return r.isExpired() ? "No longer needed" : nil
    }

    /// `ms_fold_relay` (§12.4) over one item's events in any order: what a view shows. `gap` = a missing rev (the
    /// phone cannot ask the owner; it keeps what it has until the owner's next state).
    static func foldRelay(_ events: [V2ItemState]) -> (state: V2ItemState?, ignored: Int, gap: Bool) {
        let sorted = events.sorted { ($0.rev, $0.fromRelay ? 0 : 1) < ($1.rev, $1.fromRelay ? 0 : 1) }
        var cur: V2ItemState?, ignored = 0
        for e in sorted { if V2ItemState.replaces(e, over: cur) { cur = e } else { ignored += 1 } }
        let revs = Set(events.map(\.rev).filter { $0 > 0 })
        let gap = !revs.isEmpty && revs.count != revs.max()! - revs.min()! + 1   // a hole between the revs seen
        return (cur, ignored, gap)
    }

    /// "Allow this phone" for a phone's own command (§5.7), "Allow once" for every other.
    static func allowOnce(_ c: CommandCard) -> String { c.fromPhone ? "Allow this phone once" : "Allow once" }

    /// The scope words of an Always under More… (§5.5): spelled out before the tap.
    static func always(_ c: CommandCard, senderName: String, scope: AlwaysScope) -> String {
        let who = c.fromPhone ? "this phone" : senderName
        switch scope {
        case .chat: return "Always let \(who) \(actionPlural(c.action)) in this chat"
        case .ticket: return "Always let \(who) \(actionPlural(c.action)) on this ticket"
        case .workspace: return "Always let \(who) \(actionPlural(c.action)) in this workspace"
        }
    }

    /// One line of "Who may do what here": "Management may start tickets here without asking".
    static func grantLine(_ g: GrantItem, senderName: String) -> String {
        let place: String
        switch g.scopeOf {
        case "workspace": place = "anywhere in this workspace"
        case "ticket": place = "on this ticket"
        default: place = "in this chat"
        }
        return "\(senderName) may \(actionPlural(g.action)) \(place) without asking"
    }
}

/// Where an Always from a card counts (§5.5); the chat is the default, the others only under More….
enum AlwaysScope: String, CaseIterable, Sendable { case chat, ticket, workspace }

/// The v2 messages the phone writes. `from` is always this phone; the relay sets `via` and the person.
enum V2Build {
    /// A decision on a command card (§5.4): `allow_once`, `always` (with the scope its card showed) or `no`.
    static func decision(_ c: CommandCard, choice: String, scope: AlwaysScope?, phone: String, clientId: String,
                         now: Date = Date()) -> JSONValue {
        let chat = c.message.chat ?? V2.generalChat(c.target)
        var dec: [String: JSONValue] = ["choice": .string(choice), "params_sha256": .string(c.paramsSha),
                                        "where": .string("phone"), "client_id": .string(clientId)]
        if choice == "always", let scope, scope != .chat || c.message.chat == nil {
            var sc: [String: JSONValue] = ["of": .string(scope.rawValue)]
            switch scope {
            case .chat: sc["chat"] = .string(chat)
            case .ticket: if let t = c.commandTicket ?? (c.message.ticketOwner == c.target ? c.message.ticketId : nil) { sc["ticket"] = .string(t) } else { sc["of"] = .string("chat"); sc["chat"] = .string(chat) }
            case .workspace: break
            }
            // the grant the card showed; the workspace keeps its own record and checks the scope covers the command
            dec["grant"] = .object([
                "id": .string("g_" + V2.randomTail(12)), "sender": .string(c.sender), "receiver": .string(c.target),
                "action": .string(c.action), "scope": .object(sc), "created_at": .string(V2.now(now)),
                "created_by": .string("human:\(phone)"),
            ])
        }
        let words = ["allow_once": "Allowed once", "always": "Allowed always", "no": "Not allowed"][choice] ?? "Decided"
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(c.target),
            "chat": .string(chat), "created_at": .string(V2.now(now)), "kind": .string("message"),
            "subtype": .string("decision"), "reply_to": .string(c.id), "summary": .string(words), "decision": .object(dec),
        ]
        if let t = c.message.raw["ticket"] { m["ticket"] = t }
        return .object(m)
    }

    /// An answer to a request (§12.3): the option the person tapped, with its label so every view has the words, or
    /// their own words, or Discard (§6.2, both `option: other` with `text`). The relay sets `by` from the sign-in and
    /// settles it at once; the request's workspace checks it again.
    static func answer(_ r: RequestCard, option: RequestCard.Option, phone: String, clientId: String, now: Date = Date()) -> JSONValue {
        var a: [String: JSONValue] = ["client_id": .string(clientId)]
        if option.kind == .listed {
            a["option"] = .string(option.id); a["label"] = .string(option.label)
            if option.id == "other" { a["text"] = .string(option.label) }   // an option called "Other": read as own words
        } else if option.kind == .own, let changes = r.changesOption {   // what should change, beside the choice (ORCH-5666)
            a["option"] = .string(changes.id); a["label"] = .string(changes.label); a["text"] = .string(option.label)
        } else {
            a["option"] = .string("other"); a["text"] = .string(option.label)
        }
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(r.owner),
            "chat": .string(r.message.chat ?? V2.generalChat(r.owner)), "created_at": .string(V2.now(now)),
            "kind": .string("message"), "subtype": .string("answer"), "reply_to": .string(r.id),
            "summary": .string(option.kind == .own ? ownSummary(option.label) : String(option.label.prefix(200))),
            "answer": .object(a),
        ]
        if option.kind == .discard { m["body"] = .object(["discard": .bool(true)]) }
        if let t = r.message.raw["ticket"] { m["ticket"] = t }
        return .object(m)
    }

    /// Own words as the one-line summary every message needs (§4.1): no line breaks, at most 200 characters, never a
    /// code block or a table row. The whole text is in `answer.text`.
    static func ownSummary(_ words: String) -> String {
        let breaks = CharacterSet.controlCharacters.union(.newlines), space: Unicode.Scalar = " "
        var clean = String.UnicodeScalarView()
        for u in words.unicodeScalars { clean.append(breaks.contains(u) ? space : u) }
        let line = String(clean).split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ")
        if line.isEmpty || line.contains("```") || line.contains("~~~") || line.hasPrefix("|") { return "Answered in own words" }
        let u = line.unicodeScalars
        return u.count > 200 ? String(String.UnicodeScalarView(u.prefix(199))) + "…" : line
    }

    /// A read mark (§6.3, §12.11) using the host's chat position.
    static func read(workspace: String, ticket: String?, key: String?, upTo: Int, phone: String, now: Date = Date()) -> JSONValue {
        var m: [String: JSONValue] = [
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(workspace),
            "chat": .string(ticket.map { V2.chatId(workspace: workspace, ticket: $0) } ?? V2.generalChat(workspace)),
            "created_at": .string(V2.now(now)), "kind": .string("state"), "subtype": .string("read"),
            "state": .object(["reader": .string("human:\(phone)"), "read_up_to": .int(upTo), "at": .string(V2.now(now))]),
        ]
        if let ticket {
            var t: [String: JSONValue] = ["id": .string(ticket), "owner": .string(workspace)]
            if let key, key.range(of: "^[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}$", options: .regularExpression) != nil { t["key"] = .string(key) }
            m["ticket"] = .object(t)
        }
        return .object(m)
    }

    /// Take back an Always from the phone (ORCH-2622): the grant as the workspace told it, with `taken_back_at`.
    /// The workspace keeps the grant and takes it back itself.
    static func takeBack(_ g: GrantItem, phone: String, now: Date = Date()) -> JSONValue {
        var grant = g.raw.object ?? [:]
        grant["taken_back_at"] = .string(V2.now(now))
        grant["taken_back_by"] = .string("human:\(phone)")
        return .object([
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(g.receiver),
            "chat": .string(g.scopeChat ?? V2.generalChat(g.receiver)), "created_at": .string(V2.now(now)),
            "kind": .string("state"), "subtype": .string("grant"),
            "state": .object(["grant": .object(grant), "at": .string(V2.now(now))]),
        ])
    }

    /// An @ tag with a task (§5.9): a `start_ticket` command from this phone straight to the tagged workspace, in the
    /// ticket chat it was written in. `seed` keeps the command id the same on every retry of the same message.
    static func taskCommand(to target: String, text: String, title: String, host: String, ticket: String, ticketKey: String?,
                            phone: String, seed: String, now: Date = Date()) -> JSONValue {
        let chat = V2.chatId(workspace: host, ticket: ticket)
        var cmd: [String: JSONValue] = ["target": .string(target), "title": .string(title),
                                        "task": .string(String(text.unicodeScalars.prefix(8000).map(Character.init)))]
        cmd["params_sha256"] = .string(V2.paramsSha(subtype: "start_ticket", chat: chat, command: cmd))
        var t: [String: JSONValue] = ["id": .string(ticket), "owner": .string(host)]
        if let k = ticketKey, k.range(of: "^[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}$", options: .regularExpression) != nil { t["key"] = .string(k) }
        return .object([
            "schema": .string(V2.schema), "id": .string(V2.stableId(seed + "|" + target)), "from": .string(phone),
            "to": .string(target), "chat": .string(chat), "ticket": .object(t), "created_at": .string(V2.now(now)),
            "kind": .string("command"), "subtype": .string("start_ticket"), "summary": .string(title), "command": .object(cmd),
        ])
    }

    /// Stop the helper on a ticket of `workspace` (§5.7, ORCH-5928): exactly the run the ticket's page names.
    static func stopCommand(workspace: String, ticket: String, ticketKey: String?, run: String, phone: String, now: Date = Date()) -> JSONValue {
        let chat = V2.chatId(workspace: workspace, ticket: ticket), own: [String: JSONValue] = ["id": .string(ticket), "owner": .string(workspace)]
        var cmd: [String: JSONValue] = ["target": .string(workspace), "title": .string("Stop the helper"), "task": .string(""),
                                        "ticket": .object(own), "run": .string(run)]
        cmd["params_sha256"] = .string(V2.paramsSha(subtype: "stop_ticket", chat: chat, command: cmd))
        var t = own
        if let k = ticketKey, k.range(of: "^[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}$", options: .regularExpression) != nil { t["key"] = .string(k) }
        return .object([
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(workspace),
            "chat": .string(chat), "ticket": .object(t), "created_at": .string(V2.now(now)), "kind": .string("command"),
            "subtype": .string("stop_ticket"), "summary": .string("Stop the helper"), "command": .object(cmd),
        ])
    }

    /// The card title of an @ task: the text without the tags, one line, at most 120 characters (summary rule §4.1).
    static func taskTitle(_ text: String, names: [String]) -> String {
        var t = text
        for n in names { t = t.replacingOccurrences(of: "@" + n, with: "") }
        let line = t.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }.first { !$0.isEmpty } ?? ""
        let clean = line.split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ")
        let s = clean.isEmpty ? "A task from the phone" : clean
        return s.count > 120 ? String(s.prefix(119)) + "…" : s
    }
}

/// Where a command card shows on the phone: the ticket chat it names when that chat is one the phone shows, else the
/// target workspace's General.
enum V2Place {
    static func conversation(_ c: CommandCard, workspaces: Set<String>) -> ConversationID {
        if let t = c.commandTicket, c.commandTicketOwner == c.target { return .topic(workspace: c.target, ticket: t) }
        if let t = c.message.ticketId, let owner = c.message.ticketOwner, workspaces.contains(owner),
           c.message.chat == nil || c.message.chat == V2.chatId(workspace: owner, ticket: t) {
            return .topic(workspace: owner, ticket: t)
        }
        return .general(workspace: c.target)
    }

    /// A request or note from the feed: the ticket chat when the ticket's own workspace sent it for that chat (a group
    /// chat's host sends every member's item on as itself, §12.1), else the sending workspace's General. A workspace
    /// naming someone else's ticket never puts anything into that ticket's chat.
    static func conversation(_ m: V2Message, workspaces: Set<String>) -> ConversationID {
        if let t = m.ticketId, let owner = m.ticketOwner, owner == m.from, workspaces.contains(owner),
           m.chat == nil || m.chat == V2.chatId(workspace: owner, ticket: t) {
            return .topic(workspace: owner, ticket: t)
        }
        return .general(workspace: m.from)
    }
}
