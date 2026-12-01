import CryptoKit
import Foundation

// The new message format on the phone (contracts/message-standard.md, orch.msg/2; ORCH-2600). The phone reads its v2
// items from `GET /v1/phone/items` (oldest first) and writes v2 to `POST /v1/phone/messages`: decisions on command
// cards (Allow once / Always / No), read marks, Take back of an Always, and commands for an @ tag with a task.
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

/// One item of `GET /v1/phone/items`.
struct PhoneItem: Decodable, Sendable, Equatable {
    let message: JSONValue
    var workspaceName: String? = nil
    enum CodingKeys: String, CodingKey { case message, workspaceName = "workspace_name" }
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

    /// §5.3: SHA-256 of the canonical JSON of `{subtype, target, chat, title, task, ticket, members, limits}` (missing
    /// ones left out, as the relay does).
    static func paramsSha(subtype: String, chat: String, command: [String: JSONValue]) -> String {
        var p: [String: JSONValue] = ["subtype": .string(subtype), "target": command["target"] ?? .null, "chat": .string(chat)]
        for k in ["title", "task", "ticket", "members", "limits"] { if let v = command[k] { p[k] = v } }
        return sha256(JSONValue.object(p).canonical)
    }
}

/// One v2 message as the phone reads it: the few fields its views use, the whole message kept in `raw`.
struct V2Message: Equatable, Sendable, Identifiable {
    let raw: JSONValue
    var workspaceName: String?

    init?(_ item: PhoneItem) {
        guard item.message["schema"]?.string == V2.schema, let id = item.message["id"]?.string, !id.isEmpty else { return nil }
        raw = item.message; workspaceName = item.workspaceName
    }

    var id: String { raw["id"]?.string ?? "" }
    var from: String { raw["from"]?.string ?? "" }
    var to: String { raw["to"]?.string ?? "" }
    var chat: String? { raw["chat"]?.string }
    var kind: String { raw["kind"]?.string ?? "" }
    var subtype: String { raw["subtype"]?.string ?? "" }
    var createdAt: String { raw["created_at"]?.string ?? "" }
    var summary: String { raw["summary"]?.string ?? "" }
    var replyTo: String? { raw["reply_to"]?.string }
    var ticketId: String? { raw["ticket"]?["id"]?.string }
    var ticketOwner: String? { raw["ticket"]?["owner"]?.string }
    var ticketKey: String? { raw["ticket"]?["key"]?.string }
    var command: JSONValue? { raw["command"] }
    var state: JSONValue? { raw["state"] }
}

/// A command card (§5.3, §5.7): "Management wants to start a ticket here" with its current state from the target.
struct CommandCard: Equatable, Sendable, Identifiable {
    let message: V2Message
    /// The target workspace's latest word on it (§6.2), nil = it has not said anything yet.
    var value: String? = nil
    var rev: Int = 0
    var where_: String? = nil
    var by: String? = nil
    var reason: String? = nil
    var at: String? = nil

    var id: String { message.id }
    var action: String { message.subtype }
    var target: String { message.command?["target"]?.string ?? message.to }
    var title: String { message.command?["title"]?.string ?? message.summary }
    var task: String { message.command?["task"]?.string ?? "" }
    var paramsSha: String { message.command?["params_sha256"]?.string ?? "" }
    var expiresAt: String? { message.command?["expires_at"]?.string }
    var sender: String { message.from }
    var fromPhone: Bool { sender.hasPrefix("ph_") }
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

/// An Always (§5.5) as the workspace told its phones.
struct GrantItem: Equatable, Sendable, Identifiable {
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
/// and the highest read mark per chat with the time it was set.
struct V2Fold: Equatable, Sendable {
    var commands: [String: CommandCard] = [:]
    var grants: [String: GrantItem] = [:]
    /// chat id -> (read_up_to, at): marks only grow (§6.3).
    var reads: [String: ReadMark] = [:]
    /// Item state of anything else (requests), kept for the labels: id -> (value, where).
    var items: [String: ItemState] = [:]

    struct ReadMark: Equatable, Sendable { var upTo: Int; var at: String; var ticket: String?; var workspace: String }
    struct ItemState: Equatable, Sendable { var value: String; var where_: String?; var rev: Int; var reason: String? }

    /// Values only move forward (§6.2); a lower or equal `rev` is old news.
    static let order: [String: Int] = ["open": 0, "read": 1, "allowed": 2, "answered": 3, "refused": 3, "started": 4,
                                       "expired": 5, "taken_back": 5, "finished": 6, "failed": 6]

    mutating func apply(_ m: V2Message) {
        switch m.kind {
        case "command":
            if commands[m.id] == nil { commands[m.id] = CommandCard(message: m) }
        case "state": applyState(m)
        default: break   // notes and requests come as v1 today (V2Caps.phone lists no action)
        }
    }

    private mutating func applyState(_ m: V2Message) {
        guard let st = m.state else { return }
        switch m.subtype {
        case "item":
            guard let of = st["of"]?.string, let value = st["value"]?.string else { return }
            let rev = st["rev"]?.int ?? 0
            if var c = commands[of] {
                // only the command's target settles it (§6.5; the relay checks it too)
                guard m.from == c.target, rev > c.rev || (rev == 0 && (Self.order[value] ?? -1) > (Self.order[c.value ?? ""] ?? -1)) else { return }
                c.value = value; c.rev = rev; c.where_ = st["where"]?.string; c.by = st["by"]?.string
                c.reason = st["reason"]?.string; c.at = st["at"]?.string
                commands[of] = c
            } else {
                let old = items[of]
                guard old == nil || rev > old!.rev else { return }
                items[of] = ItemState(value: value, where_: st["where"]?.string, rev: rev, reason: st["reason"]?.string)
            }
        case "grant":
            guard let g = st["grant"], let id = g["id"]?.string, g["receiver"]?.string == m.from else { return }
            // the same id from another workspace never replaces a grant (each workspace keeps only its own)
            if let old = grants[id], old.receiver != m.from || old.sender != (g["sender"]?.string ?? "") { return }
            // a Take back stays taken back: a later copy without it (an older send) never brings it to life again
            if let old = grants[id], old.takenBackAt != nil, g["taken_back_at"] == nil { return }
            grants[id] = GrantItem(raw: g)
        case "read":
            // only the ticket's own workspace tells its person's mark, and only for that ticket's chat (§6.3, §6.5);
            // this phone's own marks are already applied here
            guard let up = st["read_up_to"]?.int, up >= 0, let chat = m.chat, let t = m.ticketId, let owner = m.ticketOwner,
                  m.from == owner, chat == V2.chatId(workspace: owner, ticket: t) else { return }
            // never a time later than the message itself (a mark cannot read what was not written yet)
            let at = min(st["at"]?.string ?? m.createdAt, m.createdAt.isEmpty ? (st["at"]?.string ?? "") : m.createdAt)
            if let old = reads[chat], old.upTo >= up { return }
            reads[chat] = ReadMark(upTo: up, at: at, ticket: t, workspace: owner)
        default: break
        }
    }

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
        case "workspace": "in the workspace"
        case "other_workspace": "in another workspace"
        default: ""
        }
    }

    /// The settled label of a command card (§6.2 table); nil while it is open.
    static func label(_ c: CommandCard) -> String? {
        if c.value == nil { return c.isExpired() ? "No longer needed" : nil }
        let place = placeWord(c.where_)
        func with(_ s: String) -> String { place.isEmpty ? s : "\(s) \(place)" }
        switch c.value {
        case "open": return c.isExpired() ? "No longer needed" : nil
        case "allowed": return c.where_ == "orch" || c.by == "orch" ? "Allowed by your Always" : with("Allowed")
        case "refused": return with("Not allowed")
        case "answered": return with("Answered")
        case "started": return "Started"
        case "finished": return "Finished"
        case "failed": return "Failed"
        case "expired", "taken_back": return "No longer needed"
        default: return nil
        }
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

    /// A read mark (§6.3) of a ticket chat: `read_up_to` = chat lines read (the host numbers them in order).
    static func read(workspace: String, ticket: String, key: String?, upTo: Int, phone: String, now: Date = Date()) -> JSONValue {
        var t: [String: JSONValue] = ["id": .string(ticket), "owner": .string(workspace)]
        if let key, key.range(of: "^[A-Z][A-Z0-9]{0,9}-[1-9][0-9]{0,6}$", options: .regularExpression) != nil { t["key"] = .string(key) }
        return .object([
            "schema": .string(V2.schema), "id": .string(V2.newId()), "from": .string(phone), "to": .string(workspace),
            "chat": .string(V2.chatId(workspace: workspace, ticket: ticket)), "ticket": .object(t),
            "created_at": .string(V2.now(now)), "kind": .string("state"), "subtype": .string("read"),
            "state": .object(["reader": .string("human:\(phone)"), "read_up_to": .int(upTo), "at": .string(V2.now(now))]),
        ])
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
}
