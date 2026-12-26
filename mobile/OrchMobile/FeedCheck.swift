import Foundation

/// The phone's own check of the one device feed (ORCH-5779; contracts/msgsig.md, "A phone that reads the feed"): the same
/// rule as `IncomingCheck` for the older lists. What a workspace sent its person is shown only as the accepted key signed
/// it; from a workspace not accepted yet it waits for Accept; a changed one is refused and counted. Pure.
enum FeedCheck {
    struct Keys: Equatable, Sendable {
        /// The keys the person accepted per workspace, and each workspace's listed key (a hint for holding only).
        var accepted: [String: [[UInt8]]]
        var hints: [String: [UInt8]]
        /// "Accepted workspaces only" (Settings): an item without a signature is not shown from any workspace.
        var signedOnly: Bool
    }

    enum Verdict: Equatable, Sendable {
        /// Show this copy: rebuilt from the signed bytes (or the unsigned item itself, while the switch is off).
        case show(V2Message)
        /// The workspace is not accepted on this phone yet.
        case waits
        case refused(String)
    }

    /// An item that carries a workspace's words to the person: a message, a request, a ticket's page or the
    /// tickets a search found. State the relay
    /// wrote itself, cards and read marks have their own rules in the fold.
    static func isChecked(_ m: V2Message) -> Bool {
        guard V2Fold.toPerson(m) else { return false }
        switch m.kind {
        case "request": return true
        case "message": return !["answer", "decision"].contains(m.subtype)
        case "state": return m.subtype == "ticket" || m.subtype == "found"
        default: return false
        }
    }

    /// nil = not an item this check is for.
    static func verdict(_ m: V2Message, _ keys: Keys, nowMs: Int64 = MessageSigner.nowMs()) -> Verdict? {
        guard isChecked(m) else { return nil }
        let known = keys.accepted[m.from]
        guard let env = m.raw["envelope"], env != .null else {
            // unsigned from an accepted workspace: the signature was taken off on the way (no downgrade)
            if known != nil { return .refused("missing_signature") }
            return keys.signedOnly ? .refused(unsignedOff) : .show(m)
        }
        func read(_ accepted: [String: [[UInt8]]]) throws -> V2Message {
            let s = try MessageSignature.receiverCheckV2(plain(env), from: m.from, accepted: accepted, nowMs: nowMs, anyAge: true)
            guard s["id"]?.string == m.id else { throw MessageSignature.Refused("signed_mismatch") }
            return V2Message(signed: s, of: m)
        }
        do { return .show(try read(keys.accepted)) } catch {
            guard code(error) == "unknown_key" else { return .refused(code(error)) }
            guard let hint = keys.hints[m.from] else { return known == nil ? .waits : .refused("unknown_key") }
            do { _ = try read([m.from: [hint]]); return .waits } catch { return .refused(code(error)) }
        }
    }

    /// Only the switch kept it back; nothing says it was changed, so it is not counted as changed.
    static let unsignedOff = "unsigned"

    /// The verdicts of a pull, off the main thread (a first pull has hundreds of signatures).
    static func verdicts(_ items: [V2Message], _ keys: Keys) async -> [Verdict?] {
        await Task.detached(priority: .userInitiated) { items.map { verdict($0, keys) } }.value
    }

    private static func code(_ error: Error) -> String { (error as? MessageSignature.Refused)?.code ?? "bad_envelope" }

    /// A JSON value as JSONSerialization objects, the form `MessageSignature.readEnvelope` reads.
    static func plain(_ v: JSONValue) -> Any {
        switch v {
        case .null: return NSNull()
        case .bool(let b): return b
        case .int(let i): return i
        case .double(let d): return d
        case .string(let s): return s
        case .array(let a): return a.map(plain)
        case .object(let o): return o.mapValues(plain)
        }
    }

    static func value(_ j: MessageSignature.JSON) -> JSONValue {
        switch j {
        case .null: return .null
        case .bool(let b): return .bool(b)
        case .int(let n): return .int(Int(n))
        case .string(let s): return .string(s)
        case .array(let a): return .array(a.map(value))
        case .object(let o): return .object(o.mapValues(value))
        }
    }
}

extension V2Message {
    /// The item as its workspace signed it. Only the chat position (`seq`) and the relay's `via` come from the relay,
    /// which sets them outside the signed bytes; the envelope stays so a kept item can be checked again.
    init(signed: [String: MessageSignature.JSON], of m: V2Message) {
        var o = signed.mapValues(FeedCheck.value)
        for k in ["seq", "via", "envelope"] { o[k] = m.raw[k] }
        self.init(raw: .object(o), workspaceName: m.workspaceName, fromName: m.fromName, signed: true)
    }
}

extension V2Fold {
    /// One item with its verdict: only `show` reaches the screen, the others are counted by id for the Accept card.
    /// An item already on screen is never counted.
    mutating func take(_ m: V2Message, _ verdict: FeedCheck.Verdict?) {
        checked = true
        guard let verdict else { apply(m); return }
        if case .show(let copy) = verdict {
            waiting?[m.from]?.remove(m.id); refused?[m.from]?.remove(m.id)
            apply(copy)
            return
        }
        guard m.kind == "request" || (m.kind == "message" && !m.isQuietUpdate), requests[m.id] == nil, notes[m.id] == nil else { return }
        switch verdict {
        case .waits: waiting = Self.adding(m, to: waiting)
        case .refused(let code) where code != FeedCheck.unsignedOff: refused = Self.adding(m, to: refused)
        default: break
        }
    }
    private static func adding(_ m: V2Message, to ids: [String: Set<String>]?) -> [String: Set<String>] {
        var ids = ids ?? [:]
        ids[m.from, default: []].insert(m.id)
        return ids
    }

    /// A fold kept by an app from before this check: every message and request on it is checked once now, without the
    /// network. Its ticket pages carry no signature here: those of a workspace not accepted yet go now, the others when the
    /// next pull has read the whole feed again (`oldPages`), so a start without a connection still shows them.
    mutating func recheck(_ keys: FeedCheck.Keys) {
        let messages = Array(notes.values), cards = Array(requests.values)
        notes = [:]; requests = [:]
        for m in messages {
            if case .show(let copy) = FeedCheck.verdict(m, keys) { notes[m.id] = copy } else { take(m, FeedCheck.verdict(m, keys)) }
        }
        for c in cards {
            if case .show(let copy) = FeedCheck.verdict(c.message, keys) { requests[c.id] = RequestCard(message: copy, state: c.state) }
            else { take(c.message, FeedCheck.verdict(c.message, keys)) }
        }
        dropTickets { keys.accepted[$0] == nil && (keys.signedOnly || keys.hints[$0] != nil) }
        oldPages = true
        checked = true
    }

    /// "Accepted workspaces only" was turned on: what came without a signature goes away at once.
    mutating func dropUnsigned(_ keys: FeedCheck.Keys) {
        notes = notes.filter { $0.value.signed == true }
        requests = requests.filter { $0.value.message.signed == true }
        dropTickets { keys.accepted[$0] == nil }
        oldPages = true
    }

    /// A workspace was accepted: from now on only what its key signed counts, so what it showed unsigned goes. The feed
    /// is read again right after and brings back every signed one.
    mutating func dropUnsigned(of ws: String) {
        notes = notes.filter { $0.value.from != ws || $0.value.signed == true }
        requests = requests.filter { $0.value.owner != ws || $0.value.message.signed == true }
        dropTickets { $0 == ws }
    }

    /// Before the items of a whole new reading of the feed: the counts start again, pages never checked go.
    mutating func startReread() {
        waiting = nil; refused = nil
        if oldPages == true { dropTickets { _ in true }; oldPages = nil }
    }
}
