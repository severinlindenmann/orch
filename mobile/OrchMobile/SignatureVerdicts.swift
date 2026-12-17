import CryptoKit
import Foundation
import Security

/// Each signed message and question is checked once (ORCH-4235, step 1a of the smoothness plan). A poll used to run
/// the full receiver check (Ed25519, strict JSON, field checks) on every listed row every 10 s on the main thread.
///
/// The verdict is kept under the SHA-256 of the signed bytes (as sent, base64url), the signature and the relay's
/// routing fields (from, id, type). It is used again only while the key that signed it still holds:
/// - `ok`: that exact key is still accepted for the workspace (removed or replaced: checked again);
/// - `held`: the workspace's listed key is still that key and the person has not accepted it since;
/// - refused: the accepted and listed keys of the workspace are the ones it was refused under.
/// The time rules (expired, too old) run again on every use: they are cheap and the clock moves.
/// "Not yet valid" (future) is never kept. Thread-safe: `warm` runs the checks off the main thread before a merge,
/// so the main thread only looks verdicts up.
final class SignatureVerdicts: @unchecked Sendable {
    typealias Verdict = SignedCheck.Verdict

    /// What is saved with the snapshot for a shown row: a cold start shows it without the signature check while its
    /// key holds. The file is not trusted: `mac` (HMAC-SHA256 with this device's own key, `VerdictSeal`) proves this
    /// phone checked these signed bytes and signature under `signer`, and the copy shown is rebuilt from the signed
    /// bytes, never taken from the file.
    struct Saved: Codable, Sendable, Equatable {
        /// base64url raw key that verified it (an accepted key).
        let signer: String
        let mac: String
    }

    enum Copy: Sendable { case text(TextMessage), question(QuestionMessage) }

    private enum Entry {
        case shown(Verdict, signer: [UInt8], createdMs: Int64, expiresMs: Int64?, copy: Copy)
        case refused(String, keys: [[UInt8]])
    }

    /// Rows remembered at most; past it the oldest half goes (a miss only means one more check).
    static let limit = 4000

    private let lock = NSLock()
    private var entries: [String: Entry] = [:]
    private var order: [String] = []
    /// The device's key for `Saved.mac`; nil (keychain not readable yet): nothing is saved or restored.
    private let seal: @Sendable () -> SymmetricKey?

    init(seal: @escaping @Sendable () -> SymmetricKey? = VerdictSeal.key) { self.seal = seal }

    private static func mac(_ k: String, signer: String, _ key: SymmetricKey) -> Data {
        Data(HMAC<SHA256>.authenticationCode(for: Data("orch.verdict/1|\(k)|\(signer)".utf8), using: key))
    }

    // MARK: keys

    static func key(_ e: SignedEnvelope, from: String, id: String, type: String) -> String {
        let d = Data(SHA256.hash(data: Data(e.signed.utf8))).base64EncodedString()   // a lookup key only: base64 is cheaper than hex
        return "\(d)|\(e.sig)|\(e.keyId)|\(from)|\(id)|\(type)"
    }

    /// The keys a refusal depended on: what the person accepted for the workspace and the key it lists.
    private static func context(_ from: String, accepted: [String: [[UInt8]]], hints: [String: [UInt8]]) -> [[UInt8]] {
        (accepted[from] ?? []) + [[0xFF]] + (hints[from].map { [$0] } ?? [])
    }

    // MARK: use

    /// The verdict and the copy to show, from the store while its key holds, else from a full check that is then kept.
    func shown(_ m: TextMessage, me: String, accepted: [String: [[UInt8]]], hints: [String: [UInt8]],
               nowMs: Int64 = MessageSigner.nowMs(), signedOnly: Bool) -> (Verdict, TextMessage?) {
        guard let e = m.envelope else {
            return IncomingCheck.shown(m, me: me, accepted: accepted, hints: hints, nowMs: nowMs, signedOnly: signedOnly)
        }
        let k = Self.key(e, from: m.from, id: m.id, type: m.type)
        if let hit = lookup(k, from: m.from, accepted: accepted, hints: hints, nowMs: nowMs) {
            switch hit {
            case let (v, .text(c)?):
                var c = c; c.key = m.key; c.envelope = m.envelope   // the display key is the relay's, never signed
                return (v, c)
            case let (v, nil): return (v, nil)
            default: break
            }
        }
        let (v, s) = IncomingCheck.shown(m, me: me, accepted: accepted, hints: hints, nowMs: nowMs, signedOnly: signedOnly)
        keep(k, v, from: m.from, keyId: e.keyId, copy: s.map(Copy.text), signedTimes: s == nil ? nil : Self.times(e),
             accepted: accepted, hints: hints)
        return (v, s)
    }

    func shown(_ q: QuestionMessage, me: String, accepted: [String: [[UInt8]]], hints: [String: [UInt8]],
               nowMs: Int64 = MessageSigner.nowMs(), signedOnly: Bool) -> (Verdict, QuestionMessage?) {
        guard let e = q.envelope else {
            return IncomingCheck.shown(q, me: me, accepted: accepted, hints: hints, nowMs: nowMs, signedOnly: signedOnly)
        }
        let k = Self.key(e, from: q.from, id: q.id, type: q.type)
        if let hit = lookup(k, from: q.from, accepted: accepted, hints: hints, nowMs: nowMs) {
            switch hit {
            case let (v, .question(c)?):
                var c = c; c.key = q.key; c.envelope = q.envelope
                return (v, c)
            case let (v, nil): return (v, nil)
            default: break
            }
        }
        let (v, s) = IncomingCheck.shown(q, me: me, accepted: accepted, hints: hints, nowMs: nowMs, signedOnly: signedOnly)
        keep(k, v, from: q.from, keyId: e.keyId, copy: s.map(Copy.question), signedTimes: s == nil ? nil : Self.times(e),
             accepted: accepted, hints: hints)
        return (v, s)
    }

    /// Runs the checks of rows not seen yet, so the main thread's merge only looks them up. Call it off the main thread.
    func warm(messages: [PhoneMessage], questions: [Question], me: String, accepted: [String: [[UInt8]]],
              hints: [String: [UInt8]], signedOnly: Bool) {
        let sp = PerfSignpost.begin("SignatureVerdicts.warm"); defer { PerfSignpost.end(sp) }
        let now = MessageSigner.nowMs()
        for m in messages where !m.fromPhone && m.message.envelope != nil {
            _ = shown(m.message, me: me, accepted: accepted, hints: hints, nowMs: now, signedOnly: signedOnly)
        }
        for q in questions where q.message.envelope != nil {
            _ = shown(q.message, me: me, accepted: accepted, hints: hints, nowMs: now, signedOnly: signedOnly)
        }
    }

    // MARK: snapshot

    /// The saved verdicts of the shown rows (ok only: a held or refused row is not in the lists).
    func saved(messages: [PhoneMessage], questions: [Question]) -> [String: Saved] {
        guard let sealKey = seal() else { return [:] }
        lock.lock(); defer { lock.unlock() }
        var out: [String: Saved] = [:]
        func add(_ e: SignedEnvelope?, _ from: String, _ id: String, _ type: String) {
            guard let e else { return }
            let k = Self.key(e, from: from, id: id, type: type)
            if case let .shown(.ok, signer, _, _, _)? = entries[k] {
                let text = MessageSignature.b64urlEncode(signer)
                out[k] = Saved(signer: text, mac: Self.mac(k, signer: text, sealKey).base64EncodedString())
            }
        }
        for m in messages where !m.fromPhone { add(m.message.envelope, m.message.from, m.message.id, m.message.type) }
        for q in questions { add(q.message.envelope, q.message.from, q.message.id, q.message.type) }
        return out
    }

    /// A cold start: each saved verdict whose seal holds is kept as checked (no Ed25519 again); the copy to show is
    /// rebuilt from the row's signed bytes (a strict read only). The lookup then still asks that the key is accepted
    /// and runs the time rules. A row with no saved verdict, a broken seal or bytes that do not read is checked in full.
    func restore(_ saved: [String: Saved], messages: [PhoneMessage], questions: [Question]) {
        guard !saved.isEmpty, let sealKey = seal() else { return }
        let sp = PerfSignpost.begin("SignatureVerdicts.restore"); defer { PerfSignpost.end(sp) }
        func sealed(_ e: SignedEnvelope, _ from: String, _ id: String, _ type: String) -> (String, [UInt8], [String: MessageSignature.JSON])? {
            let k = Self.key(e, from: from, id: id, type: type)
            guard let s = saved[k], let mac = Data(base64Encoded: s.mac),
                  HMAC<SHA256>.isValidAuthenticationCode(mac, authenticating: Data("orch.verdict/1|\(k)|\(s.signer)".utf8), using: sealKey),
                  let signer = MessageSignature.b64urlDecodeStrict(s.signer), MessageSignature.keyId(signer) == e.keyId,
                  let raw = MessageSignature.b64urlDecodeStrict(e.signed), let j = try? MessageSignature.readStrictJSON(raw),
                  j["id"]?.string == id, j["from"]?.string == from, j["type"]?.string == type else { return nil }
            return (k, signer, j)
        }
        var found: [(String, Entry)] = []
        for m in messages where !m.fromPhone {
            guard let e = m.message.envelope, let r = sealed(e, m.message.from, m.message.id, m.message.type),
                  let copy = IncomingCheck.rebuilt(m.message, r.2), let created = r.2["created_ms"]?.int else { continue }
            found.append((r.0, .shown(.ok, signer: r.1, createdMs: created, expiresMs: r.2["expires_ms"]?.int, copy: .text(copy))))
        }
        for q in questions {
            guard let e = q.message.envelope, let r = sealed(e, q.message.from, q.message.id, q.message.type),
                  let copy = IncomingCheck.rebuilt(q.message, r.2), let created = r.2["created_ms"]?.int else { continue }
            found.append((r.0, .shown(.ok, signer: r.1, createdMs: created, expiresMs: r.2["expires_ms"]?.int, copy: .question(copy))))
        }
        lock.lock(); defer { lock.unlock() }
        for (k, e) in found { insert(k, e) }
    }

    func clear() {
        lock.lock(); entries = [:]; order = []; lock.unlock()
    }

    var count: Int { lock.lock(); defer { lock.unlock() }; return entries.count }

    // MARK: inside

    private func lookup(_ k: String, from: String, accepted: [String: [[UInt8]]], hints: [String: [UInt8]],
                        nowMs: Int64) -> (Verdict, Copy?)? {
        lock.lock(); let entry = entries[k]; lock.unlock()
        guard let entry else { return nil }
        switch entry {
        case let .shown(v, signer, created, expires, copy):
            switch v {
            case .ok: guard accepted[from]?.contains(signer) == true else { return nil }
            case .held: guard hints[from] == signer, accepted[from]?.contains(signer) != true else { return nil }
            default: return nil
            }
            if let exp = expires { if nowMs >= exp { return (.refused("expired"), nil) } }
            else if created < nowMs - MessageSignature.maxAgeMs { return (.refused("too_old"), nil) }
            return (v, copy)
        case let .refused(code, keys):
            guard keys == Self.context(from, accepted: accepted, hints: hints) else { return nil }
            return (.refused(code), nil)
        }
    }

    private func keep(_ k: String, _ v: Verdict, from: String, keyId: String, copy: Copy?, signedTimes: (Int64, Int64?)?,
                      accepted: [String: [[UInt8]]], hints: [String: [UInt8]]) {
        let entry: Entry
        switch v {
        case .ok:
            guard let copy, let t = signedTimes,
                  let signer = (accepted[from] ?? []).first(where: { MessageSignature.keyId($0) == keyId }) else { return }
            entry = .shown(.ok, signer: signer, createdMs: t.0, expiresMs: t.1, copy: copy)
        case .held:
            guard let copy, let t = signedTimes, let signer = hints[from] else { return }
            entry = .shown(.held, signer: signer, createdMs: t.0, expiresMs: t.1, copy: copy)
        case .refused(let code):
            guard code != "future" else { return }   // valid later: checked again
            entry = .refused(code, keys: Self.context(from, accepted: accepted, hints: hints))
        case .unsigned: return
        }
        lock.lock(); insert(k, entry); lock.unlock()
    }

    /// Call with the lock held.
    private func insert(_ k: String, _ e: Entry) {
        if entries.updateValue(e, forKey: k) == nil { order.append(k) }
        if entries.count > Self.limit {
            let drop = order.prefix(order.count / 2)
            for d in drop { entries[d] = nil }
            order.removeFirst(drop.count)
        }
    }

    /// `created_ms` and `expires_ms` of the signed bytes (already checked: only the two numbers are read).
    private static func times(_ e: SignedEnvelope) -> (Int64, Int64?)? {
        guard let raw = MessageSignature.b64urlDecodeStrict(e.signed),
              let m = try? MessageSignature.readStrictJSON(raw), let created = m["created_ms"]?.int else { return nil }
        return (created, m["expires_ms"]?.int)
    }
}

/// This device's own key for the saved verdicts (ORCH-4235): 256 random bits in the keychain, this device only, never
/// in a backup. Without it a changed snapshot file could claim a row was checked. Read once per start.
enum VerdictSeal {
    private static let service = "io.severin.orch.mobile"
    private static let account = "verdict-seal-v1"
    private final class Memo: @unchecked Sendable { let lock = NSLock(); var key: SymmetricKey? }
    private static let memo = Memo()

    /// The key, made on first use; nil while the keychain cannot be read (a start before the first unlock).
    static func key() -> SymmetricKey? {
        memo.lock.lock(); defer { memo.lock.unlock() }
        if let k = memo.key { return k }
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                   kSecAttrAccount as String: account]
        var q = base
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        let status = SecItemCopyMatching(q as CFDictionary, &out)
        if status == errSecSuccess, let d = out as? Data, d.count == 32 {
            memo.key = SymmetricKey(data: d); return memo.key
        }
        guard status == errSecItemNotFound || status == errSecSuccess else { return nil }
        SecItemDelete(base as CFDictionary)
        let fresh = SymmetricKey(size: .bits256)
        var add = base
        add[kSecValueData as String] = fresh.withUnsafeBytes { Data($0) }
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { return nil }
        memo.key = fresh
        return fresh
    }
}
