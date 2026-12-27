import CryptoKit
import Foundation

// The Inbox on the phone (ORCH-4005; contracts/relay-api.md "The Inbox on the phone", vectors/inbox-phone-v1.json).
// The workspace sends each phone its Inbox grouped by drop (`body.inbox_view` on a quiet note); the phone acts on its
// items with `body.inbox` (put, new, back, delete, restore, load). Look M (owner's pick on ORCH-3997): B's drop cards with
// big tiles, C's proposal line, ONE main button that names the ticket. Words are the dashboard's (pages/inbox.js).

/// `body.inbox_view` (message.schema.json `inbox_view`).
struct InboxSnapshot: Codable, Sendable, Equatable {
    struct TicketRef: Codable, Sendable, Equatable, Hashable {
        var id: String
        var key: String? = nil
        var title: String
        var label: String { [key, title].compactMap { $0 }.joined(separator: " ") }
        var short: String { key ?? title }
    }
    struct Done: Codable, Sendable, Equatable {
        var clientId: String
        var ok: Bool
        var words: String? = nil
        var ticket: TicketRef? = nil
    }
    struct Proposal: Codable, Sendable, Equatable {
        var ticket: TicketRef? = nil
        var sure: Int? = nil
        var why: String
    }
    struct Meta: Codable, Sendable, Equatable {
        var taken: String? = nil
        var place: String? = nil
        var camera: String? = nil
    }
    struct Thumb: Codable, Sendable, Equatable { var blobId: String; var size: Int }
    struct Item: Codable, Sendable, Equatable, Identifiable {
        var id: String
        var kind: String          // picture | voice | text | file
        var name: String? = nil
        var words: String? = nil
        var thumb: Thumb? = nil
        var meta: Meta? = nil
        var `where`: String       // waiting | ticket
        var ticket: TicketRef? = nil
        var how: String? = nil
        var secret: Bool? = nil
        var waiting: Bool { `where` == "waiting" }
    }
    struct Group: Codable, Sendable, Equatable, Identifiable {
        var batch: String
        var cameAt: String
        var source: String
        var mine: Bool? = nil
        var message: String? = nil
        var fromName: String? = nil
        var proposal: Proposal? = nil
        var itemsMore: Int? = nil
        var items: [Item]
        var id: String { batch }
    }
    var rev: Int
    var at: String
    var waiting: Int
    var byItselfToday: Int? = nil
    var byItself: [String]? = nil
    var more: Int? = nil
    var done: [Done]? = nil
    var groups: [Group]
}

/// `body.inbox` (message.schema.json `inbox`): the person's action on Inbox items from the phone.
struct InboxAction: Codable, Sendable, Equatable {
    enum Do: String, Codable, Sendable { case put, new, back, delete, restore, load }
    var `do`: Do
    var items: [String]? = nil
    var ticket: String? = nil
    var title: String? = nil

    var isValid: Bool {
        let ids = items ?? []
        guard ids.allSatisfy({ $0.range(of: "^m_[a-z0-9]{16}$", options: .regularExpression) != nil }),
              ids.count <= InboxRules.maxItems, Set(ids).count == ids.count else { return false }
        if `do` == .load { return items == nil && ticket == nil && title == nil }
        guard !ids.isEmpty else { return false }
        if `do` == .put { guard let t = ticket, t.range(of: "^t_[a-z0-9]{6,16}$", options: .regularExpression) != nil else { return false } }
        else if ticket != nil { return false }
        if let t = title { guard `do` == .new, !t.isEmpty, t.count <= 120, InboxRules.isPlain(t) else { return false } }
        return true
    }
}

/// An action the person chose: shown at once with Undo, sent when the window ends (the answers' Undo, ORCH-3434).
struct InboxPending: Sendable, Equatable, Identifiable {
    /// refused: the workspace said no (`done.ok` false); its words stay on the drop's card until the person closes them.
    enum Phase: Sendable, Equatable { case chosen, sending, sent, failed, refused }
    var id: String { clientId }
    var clientId = UUID().uuidString.lowercased()
    var workspace: String
    var action: InboxAction
    /// What the strip says ("Put 3 on ORCH-412 Kitchen offer Meier").
    var words: String
    /// The ticket a put goes to, as the card shows it.
    var target: InboxSnapshot.TicketRef? = nil
    var phase: Phase = .chosen
    var at = Date()
    var refusal: String? = nil
    /// Undo is offered while nothing is on its way: before the send, and once it arrived.
    var canUndo: Bool { (phase == .chosen || phase == .sent) && [.put, .new, .delete].contains(action.do) }
}

enum InboxRules {
    static let maxItems = 40
    /// A view older than this (and no answer to the phone's load) says "as of …".
    static let staleAfter: TimeInterval = 300
    /// The phone asks for a fresh view on opening the tab when its view is older than this.
    static let loadAfter: TimeInterval = 60
    /// A sent action whose `done` never came stops overlaying the view after this.
    static let pendingWait: TimeInterval = 120

    static func isPlain(_ s: String) -> Bool {
        s.range(of: "[\\u0000-\\u001f\\u007f-\\u009f\\u061c\\u200b-\\u200f\\u2028\\u2029\\u202a-\\u202e\\u2060-\\u2064\\u2066-\\u2069\\ufeff]",
                options: .regularExpression) == nil
    }

    // MARK: Which view

    /// The newest of two views of one workspace: the workspace's clock first, then its count.
    static func newer(_ a: InboxSnapshot, than b: InboxSnapshot?) -> Bool {
        guard let b else { return true }
        return (a.at, a.rev) > (b.at, b.rev)
    }

    /// The group id the workspace gives a share of this phone (`inbox_drop.from_phone`: b_ + sha256(message id)[:16]).
    static func batch(ofMessage id: String) -> String {
        "b_" + String(sha256Hex(Data(id.utf8)).prefix(16))
    }

    // MARK: Words (the dashboard's, pages/inbox.js)

    private static let kindWords: [(String, String, String)] = [("picture", "a photo", "photos"), ("voice", "a voice note", "voice notes"),
                                                                ("text", "a note", "notes"), ("file", "a file", "files")]
    /// "3 photos and a voice note".
    static func title(_ items: [InboxSnapshot.Item]) -> String {
        var n: [String: Int] = [:]
        for it in items { n[it.kind, default: 0] += 1 }
        let parts = kindWords.compactMap { k, one, many -> String? in
            guard let c = n[k], c > 0 else { return nil }
            return c == 1 ? one : "\(c) \(many)"
        }
        let s = parts.count > 1 ? parts.dropLast().joined(separator: ", ") + " and " + parts.last! : parts.first ?? "a drop"
        return s.prefix(1).uppercased() + s.dropFirst()
    }

    private static let outside: [String: String] = ["mail": "Mail", "webhook": "Website form", "tool": "Other apps", "workspace": "Other workspace"]
    /// "from this phone", "from your phone", "dropped by you", "From outside: Mail · offers@example.com".
    static func from(_ g: InboxSnapshot.Group) -> String {
        switch g.source {
        case "phone": return g.mine == true ? "from this phone" : "from your phone"
        case "computer": return "dropped by you"
        default:
            let name = outside[g.source] ?? "Outside"
            let who = (g.fromName ?? "").trimmingCharacters(in: .whitespaces)
            return "From outside: " + name + (who.isEmpty || who.lowercased() == g.source ? "" : " · " + who)
        }
    }
    static func isOutside(_ g: InboxSnapshot.Group) -> Bool { outside[g.source] != nil || !["phone", "computer"].contains(g.source) }

    /// "72% sure", nil without a ticket.
    static func sure(_ p: InboxSnapshot.Proposal?) -> String? {
        guard let p, p.ticket != nil, let s = p.sure else { return nil }
        return "\(s)% sure"
    }

    /// The ONE main button of a drop: "Put all 4 on ORCH-412 Kitchen offer Meier" (all waiting items), "Put 3 on …"
    /// (a selection), "Put on …" (one item); "New ticket" when orch proposes one; nil without a proposal (then the
    /// card offers Other ticket first) or with nothing waiting.
    static func main(_ g: InboxSnapshot.Group, selected: Set<String>? = nil) -> String? {
        let waiting = g.items.filter(\.waiting)
        guard !waiting.isEmpty, let p = g.proposal else { return nil }
        guard let t = p.ticket else { return "New ticket" }
        let picked = selected.map { s in waiting.filter { s.contains($0.id) } } ?? waiting
        guard !picked.isEmpty else { return nil }
        let n = picked.count
        let count = n == 1 ? "" : n == waiting.count ? "all \(n) " : "\(n) "
        return "Put " + count + "on " + t.label
    }

    /// The selection bar above the tab bar: "Put 3 on ORCH-412" (or "Put 3 on…" without a proposal).
    static func barWords(count: Int, target: InboxSnapshot.TicketRef?) -> String {
        "Put \(count) on" + (target.map { " " + $0.short } ?? "…")
    }
    /// The green button of the bar for picked items: the proposed ticket, a new one, or the list to choose from.
    enum BarMain: Equatable { case put(InboxSnapshot.TicketRef), new, choose }
    static func barMain(_ g: InboxSnapshot.Group) -> BarMain {
        guard let p = g.proposal else { return .choose }
        return p.ticket.map(BarMain.put) ?? .new
    }
    /// Above the buttons of the bar: "2 picked, for PIL-412 Kitchen offer Meier".
    static func pickedWords(_ n: Int, for target: InboxSnapshot.TicketRef?) -> String {
        "\(n) picked" + (target.map { ", for " + $0.label } ?? "")
    }
    /// "3 of 4 selected".
    static func selectedWords(_ n: Int, of all: Int) -> String { "\(n) of \(all) selected" }

    /// The slim strip: "4 put by themselves today".
    static func strip(_ v: InboxSnapshot) -> String? {
        guard let n = v.byItselfToday, n > 0 else { return nil }
        return n == 1 ? "1 put by itself today" : "\(n) put by themselves today"
    }

    /// "On ORCH-412" under an item that is on a ticket.
    static func onTicket(_ it: InboxSnapshot.Item) -> String? { it.ticket.map { "On " + $0.short } }

    /// What an item is called on its tile and when it opens.
    static func name(_ it: InboxSnapshot.Item) -> String {
        if it.secret == true { return "A file with a password or key" }
        switch it.kind {
        case "voice": return "Voice note"
        case "text": return it.words ?? "Note"
        case "picture":
            let n = it.name ?? "Photo"
            return n.replacingOccurrences(of: "\\.(jpe?g|png|heic|heif|webp|gif)$", with: "", options: [.regularExpression, .caseInsensitive])
        default: return it.name ?? "File"
        }
    }

    /// "Taken 17 Dec 13:40 · 47.3769, 8.5417 · iPhone 17": the picture's own clock, never moved to another zone.
    static func details(_ m: InboxSnapshot.Meta?, voice: Bool = false) -> [String] {
        guard let m else { return [] }
        var out: [String] = []
        if let t = m.taken, let words = takenWords(t) { out.append((voice ? "Recorded " : "Taken ") + words) }
        if let p = m.place, !p.isEmpty { out.append(p) }
        if let c = m.camera, !c.isEmpty { out.append(c) }
        return out
    }
    static func takenWords(_ taken: String) -> String? {
        let parts = taken.prefix(16).split(whereSeparator: { "-T:".contains($0) }).compactMap { Int($0) }
        guard parts.count == 5, (1...12).contains(parts[1]) else { return nil }
        let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        return String(format: "%d %@ %d %02d:%02d", parts[2], months[parts[1] - 1], parts[0], parts[3], parts[4])
    }

    // MARK: Pending actions over the view

    /// The view as the person should see it now: actions that are chosen or sent (and not yet named in `done`) are
    /// shown as done. Put and New ticket move items onto the ticket, Delete takes them away, Back and Restore make them
    /// wait again.
    static func overlay(_ v: InboxSnapshot, _ pending: [InboxPending], now: Date = Date()) -> InboxSnapshot {
        let answered = Set((v.done ?? []).map(\.clientId))
        var out = v
        for p in pending where !answered.contains(p.clientId) && p.phase != .failed && p.phase != .refused {
            if p.phase == .sent && now.timeIntervalSince(p.at) > pendingWait { continue }
            let ids = Set(p.action.items ?? [])
            for gi in out.groups.indices {
                switch p.action.do {
                case .delete:
                    out.groups[gi].items.removeAll { ids.contains($0.id) }
                case .put, .new:
                    for ii in out.groups[gi].items.indices where ids.contains(out.groups[gi].items[ii].id) {
                        out.groups[gi].items[ii].where = "ticket"
                        out.groups[gi].items[ii].ticket = p.target ?? .init(id: "t_pending", title: "New ticket")
                        out.groups[gi].items[ii].how = "person"
                    }
                case .back, .restore:
                    for ii in out.groups[gi].items.indices where ids.contains(out.groups[gi].items[ii].id) {
                        out.groups[gi].items[ii].where = "waiting"
                        out.groups[gi].items[ii].ticket = nil
                    }
                case .load: break
                }
            }
        }
        out.groups.removeAll { $0.items.isEmpty }
        // the workspace's own count also holds items past the view's cap: move it by what changed here only
        let shown = { (x: InboxSnapshot) in x.groups.reduce(0) { $0 + $1.items.filter(\.waiting).count } }
        out.waiting = max(0, v.waiting + shown(out) - shown(v))
        return out
    }

    /// The workspace's answer to an action, once its view names it.
    static func answer(_ v: InboxSnapshot?, clientId: String) -> InboxSnapshot.Done? { v?.done?.first { $0.clientId == clientId } }

    /// Waiting groups first (newest first), then groups put today.
    static func split(_ v: InboxSnapshot) -> (waiting: [InboxSnapshot.Group], put: [InboxSnapshot.Group]) {
        (v.groups.filter { $0.items.contains(where: \.waiting) }, v.groups.filter { !$0.items.contains(where: \.waiting) })
    }

    /// "as of 4 min ago" when the view is old.
    static func staleWords(receivedAt: Date, now: Date = Date()) -> String? {
        let age = now.timeIntervalSince(receivedAt)
        guard age > staleAfter else { return nil }
        let m = Int(age / 60)
        return m < 60 ? "as of \(m) min ago" : "as of \(m / 60) h ago"
    }
}

private func sha256Hex(_ d: Data) -> String { SHA256.hash(data: d).map { String(format: "%02x", $0) }.joined() }
