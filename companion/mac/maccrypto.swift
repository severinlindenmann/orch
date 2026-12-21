import CryptoKit
import Foundation
import Security

// A person's Mac (ORCH-4451): the Mac's keys, signed messages version 2, sealing and the key check.
// Contracts: msgsig.md "Version 2", crypto.md §4, message-standard.md §13. Test examples:
// contracts/vectors/msgsig-v2-p256.json, mac-seal-v1.json, mac-check-v1.json (`--mac-selftest <vectors dir>`).
// The strict JSON reader, base64url and the Ed25519 check are the phone's (mobile/OrchMobile/MessageSignature.swift,
// compiled in by build.sh), so the two apps read signed bytes the same way.

typealias MS = MessageSignature

struct MacRefused: Error, Equatable, CustomStringConvertible {
    let code: String
    let why: String
    init(_ code: String, _ why: String = "") { self.code = code; self.why = why }
    var description: String { why.isEmpty ? code : "\(code): \(why)" }
}

// MARK: - keys

/// The Mac's sign key: ECDSA P-256, signatures in the low-S `r ‖ s` form.
protocol MacSignKey {
    /// 33 bytes SEC1 compressed
    var publicKey: [UInt8] { get }
    /// ECDSA P-256 / SHA-256 over `data`, 64 bytes, low S
    func sign(_ data: [UInt8]) throws -> [UInt8]
}

/// The Mac's seal key: P-256 key agreement, opens what workspaces seal to it.
protocol MacSealKey {
    /// 65 bytes SEC1 uncompressed
    var publicKey: [UInt8] { get }
    func open(enc: [UInt8], ciphertext: [UInt8], info: [UInt8]) throws -> [UInt8]
}

struct SoftSignKey: MacSignKey {
    let key: P256.Signing.PrivateKey
    var publicKey: [UInt8] { [UInt8](key.publicKey.compressedRepresentation) }
    func sign(_ data: [UInt8]) throws -> [UInt8] {
        MacCrypto.lowS([UInt8](try key.signature(for: Data(data)).rawRepresentation))
    }
}

struct SoftSealKey: MacSealKey {
    let key: P256.KeyAgreement.PrivateKey
    var publicKey: [UInt8] { [UInt8](key.publicKey.x963Representation) }
    func open(enc: [UInt8], ciphertext: [UInt8], info: [UInt8]) throws -> [UInt8] {
        var r = try HPKE.Recipient(privateKey: key, ciphersuite: MacCrypto.suite, info: Data(info), encapsulatedKey: Data(enc))
        return [UInt8](try r.open(Data(ciphertext)))
    }
}

struct EnclaveSignKey: MacSignKey {
    let key: SecureEnclave.P256.Signing.PrivateKey
    var publicKey: [UInt8] { [UInt8](key.publicKey.compressedRepresentation) }
    func sign(_ data: [UInt8]) throws -> [UInt8] {
        MacCrypto.lowS([UInt8](try key.signature(for: Data(data)).rawRepresentation))
    }
}

struct EnclaveSealKey: MacSealKey {
    let key: SecureEnclave.P256.KeyAgreement.PrivateKey
    var publicKey: [UInt8] { [UInt8](key.publicKey.x963Representation) }
    func open(enc: [UInt8], ciphertext: [UInt8], info: [UInt8]) throws -> [UInt8] {
        var r = try HPKE.Recipient(privateKey: key, ciphersuite: MacCrypto.suite, info: Data(info), encapsulatedKey: Data(enc))
        return [UInt8](try r.open(Data(ciphertext)))
    }
}

/// Where the Mac's two keys live. The real one is the Secure Enclave (the private keys never leave the chip; the
/// Keychain keeps only the chip's wrapped handle, this device only). Tests use plain keys in a folder.
protocol MacKeyStore {
    func signKey() throws -> MacSignKey
    func sealKey() throws -> MacSealKey
}

/// Secure Enclave keys, made once and kept (design note §2.1): the sign key works after the first unlock (it signs
/// "locked" and refusals too), the seal key only while the Mac is unlocked (no request is opened while locked).
final class EnclaveKeyStore: MacKeyStore {
    static let service = "orch Companion mac keys"
    private var sign: MacSignKey?
    private var seal: MacSealKey?

    func signKey() throws -> MacSignKey {
        if let sign { return sign }
        let k: SecureEnclave.P256.Signing.PrivateKey
        if let d = Self.read("sign") {
            k = try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: d)
        } else {
            k = try SecureEnclave.P256.Signing.PrivateKey(accessControl: try Self.access(kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly))
            try Self.write("sign", k.dataRepresentation)
        }
        sign = EnclaveSignKey(key: k)
        return sign!
    }

    func sealKey() throws -> MacSealKey {
        if let seal { return seal }
        let k: SecureEnclave.P256.KeyAgreement.PrivateKey
        if let d = Self.read("seal") {
            k = try SecureEnclave.P256.KeyAgreement.PrivateKey(dataRepresentation: d)
        } else {
            k = try SecureEnclave.P256.KeyAgreement.PrivateKey(accessControl: try Self.access(kSecAttrAccessibleWhenUnlockedThisDeviceOnly))
            try Self.write("seal", k.dataRepresentation)
        }
        seal = EnclaveSealKey(key: k)
        return seal!
    }

    private static func access(_ when: CFString) throws -> SecAccessControl {
        var err: Unmanaged<CFError>?
        guard let a = SecAccessControlCreateWithFlags(nil, when, .privateKeyUsage, &err) else {
            throw MacRefused("no_key", "the Mac refused to make a key")
        }
        return a
    }

    private static func read(_ name: String) -> Data? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: name, kSecReturnData as String: true]
        var out: CFTypeRef?
        return SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess ? out as? Data : nil
    }

    private static func write(_ name: String, _ d: Data) throws {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service,
                                kSecAttrAccount as String: name, kSecValueData as String: d,
                                kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        SecItemDelete(q as CFDictionary)
        guard SecItemAdd(q as CFDictionary, nil) == errSecSuccess else { throw MacRefused("no_key", "the Keychain refused the key") }
    }
}

/// Plain keys in a folder, for tests and the headless test mode only (ORCH_COMPANION_TEST_KEYS).
final class FileMacKeyStore: MacKeyStore {
    let dir: URL
    init(dir: URL) { self.dir = dir }
    func signKey() throws -> MacSignKey { SoftSignKey(key: try P256.Signing.PrivateKey(rawRepresentation: raw("mac-sign"))) }
    func sealKey() throws -> MacSealKey { SoftSealKey(key: try P256.KeyAgreement.PrivateKey(rawRepresentation: raw("mac-seal"))) }
    private func raw(_ name: String) throws -> Data {
        let f = dir.appendingPathComponent(name)
        if let d = try? Data(contentsOf: f), d.count == 32 { return d }
        let d = name == "mac-sign" ? P256.Signing.PrivateKey().rawRepresentation : P256.KeyAgreement.PrivateKey().rawRepresentation
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try d.write(to: f, options: .atomic)
        chmod(f.path, 0o600)
        return d
    }
}

// MARK: - the crypto pieces

enum MacCrypto {
    static let suite = HPKE.Ciphersuite.P256_SHA256_AES_GCM_256
    static let magic = Array("OMS1".utf8)
    static let inlineMax = 64 * 1024
    static let fileMax = 25 * 1024 * 1024
    static let crockford = Array("0123456789ABCDEFGHJKMNPQRSTVWXYZ")

    // P-256 group order n and n/2 (big-endian)
    static let n: [UInt8] = MS.hexBytes("ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551")
    static let halfN: [UInt8] = MS.hexBytes("7fffffff800000007fffffffffffffffde737d56d38bcf4279dce5617e3192a8")

    static func cmp(_ a: ArraySlice<UInt8>, _ b: [UInt8]) -> Int {
        for (x, y) in zip(a, b) where x != y { return x < y ? -1 : 1 }
        return 0
    }

    /// n - s for a 32-byte s
    static func subFromN(_ s: ArraySlice<UInt8>) -> [UInt8] {
        var out = [UInt8](repeating: 0, count: 32)
        var borrow = 0
        let sa = Array(s)
        for i in stride(from: 31, through: 0, by: -1) {
            var d = Int(n[i]) - Int(sa[i]) - borrow
            borrow = d < 0 ? 1 : 0
            if d < 0 { d += 256 }
            out[i] = UInt8(d)
        }
        return out
    }

    /// The signer's rule: a high S becomes n - s, so one message has one valid signature.
    static func lowS(_ sig: [UInt8]) -> [UInt8] {
        guard sig.count == 64, cmp(sig[32...], halfN) > 0 else { return sig }
        return Array(sig[0..<32]) + subFromN(sig[32...])
    }

    static func sha256(_ b: [UInt8]) -> [UInt8] { Array(SHA256.hash(data: b)) }
    static func hex(_ b: [UInt8]) -> String { b.map { String(format: "%02x", $0) }.joined() }

    static func p256KeyHash(_ pub: [UInt8]) -> [UInt8] { sha256(Array("p256".utf8) + pub) }
    static func p256KeyId(_ pub: [UInt8]) -> String { hex(Array(p256KeyHash(pub).prefix(8))) }

    /// Crockford base32 of the first 160 bits of a key hash, 8 groups of 4 (msgsig.md)
    static func fingerprint(hash: [UInt8]) -> String {
        var out: [Character] = []
        var acc: UInt32 = 0
        var bits = 0
        for b in hash.prefix(20) {
            acc = (acc << 8) | UInt32(b)
            bits += 8
            while bits >= 5 {
                bits -= 5
                out.append(crockford[Int((acc >> UInt32(bits)) & 31)])
            }
            acc &= (1 << UInt32(bits)) - 1
        }
        return stride(from: 0, to: 32, by: 4).map { String(out[$0..<$0 + 4]) }.joined(separator: " ")
    }

    /// The first 4 characters people see on every card ("Pilatus · 7KQ2").
    static func shortFingerprint(ed25519 pub: [UInt8]) -> String { String(MS.fingerprint(pub).prefix(4)) }

    /// A new id: prefix + 26 Crockford characters holding 128 random bits.
    static func newId(_ prefix: String) -> String {
        var r = [UInt8](repeating: 0, count: 16)
        _ = SecRandomCopyBytes(kSecRandomDefault, 16, &r)
        var acc: UInt64 = 0
        var bits = 0
        var out: [Character] = []
        // 128 bits as 26 groups of 5 (the first group holds 3 bits)
        bits = 2  // pad two zero bits at the front: 130 = 26 * 5
        for b in r {
            acc = (acc << 8) | UInt64(b)
            bits += 8
            while bits >= 5 {
                bits -= 5
                out.append(crockford[Int((acc >> UInt64(bits)) & 31)])
            }
            acc &= (1 << UInt64(bits)) - 1
        }
        return prefix + String(out)
    }

    static func isId(_ s: String?, _ prefix: String) -> Bool {
        guard let s, s.hasPrefix(prefix) else { return false }
        let rest = s.dropFirst(prefix.count)
        return rest.count == 26 && rest.allSatisfy { crockford.contains($0) }
    }

    static func random32() -> [UInt8] {
        var r = [UInt8](repeating: 0, count: 32)
        _ = SecRandomCopyBytes(kSecRandomDefault, 32, &r)
        return r
    }

    // MARK: signatures v2

    /// Verify ECDSA P-256 / SHA-256: 33-byte compressed key, 64-byte r ‖ s, r and s in 1..n-1, low S only.
    static func verifyP256(pub: [UInt8], data: [UInt8], sig: [UInt8]) -> Bool {
        guard pub.count == 33, pub[0] == 2 || pub[0] == 3, sig.count == 64,
              let key = try? P256.Signing.PublicKey(compressedRepresentation: pub) else { return false }
        let r = sig[0..<32], s = sig[32...]
        let zero = [UInt8](repeating: 0, count: 32)
        guard cmp(r, zero) > 0, cmp(r, n) < 0, cmp(s, zero) > 0, cmp(s, halfN) <= 0,
              let es = try? P256.Signing.ECDSASignature(rawRepresentation: sig) else { return false }
        return key.isValidSignature(es, for: Data(data))
    }

    static func signatureInput(purpose: String, signed: [UInt8]) -> [UInt8] {
        MS.tag + [0] + Array(purpose.utf8) + [0] + signed
    }

    /// A version 2 envelope over `signed`, as the wire object.
    static func envelopeV2(signed: [UInt8], purpose: String, key: MacSignKey) throws -> [String: Any] {
        let sig = try key.sign(signatureInput(purpose: purpose, signed: signed))
        return ["sig_v": 2, "key_id": p256KeyId(key.publicKey), "signed": MS.b64urlEncode(signed), "sig": MS.b64urlEncode(sig)]
    }

    /// Read a version 2 envelope (msgsig.md "Version 2"): exactly sig_v, key_id, signed, sig.
    static func readEnvelopeV2(_ env: Any?) throws -> MS.Envelope {
        guard let env, !(env is NSNull) else { throw MacRefused("missing_signature") }
        guard let e = env as? [String: Any] else { throw MacRefused("bad_envelope", "not an object") }
        guard Set(e.keys).isSubset(of: ["sig_v", "key_id", "signed", "sig"]) else { throw MacRefused("bad_envelope", "unknown field") }
        guard let v = e["sig_v"] as? NSNumber, CFGetTypeID(v) != CFBooleanGetTypeID(), !CFNumberIsFloatType(v), v == 2 else {
            throw MacRefused("bad_envelope", "sig_v")
        }
        let sigAny = e["sig"]
        if sigAny == nil || sigAny is NSNull || (sigAny as? String) == "" { throw MacRefused("missing_signature") }
        guard let kid = e["key_id"] as? String, kid.utf8.count == 16,
              kid.utf8.allSatisfy({ ($0 >= 48 && $0 <= 57) || ($0 >= 97 && $0 <= 102) }) else { throw MacRefused("bad_envelope", "key_id") }
        guard let st = e["signed"] as? String, let signed = MS.b64urlDecodeStrict(st) else { throw MacRefused("bad_envelope", "signed") }
        guard let ss = sigAny as? String, ss.utf8.count == 86, let sig = MS.b64urlDecodeStrict(ss), sig.count == 64 else {
            throw MacRefused("bad_envelope", "sig")
        }
        guard (2...MS.maxSignedBytes).contains(signed.count) else { throw MacRefused("bad_envelope", "signed size") }
        return MS.Envelope(keyId: kid, signed: signed, sig: sig)
    }

    /// Envelope v2 + the one key it must be signed with → the signed object.
    static func verifyV2(_ env: Any?, purpose: String, pub: [UInt8]) throws -> [String: MS.JSON] {
        let e = try readEnvelopeV2(env)
        guard e.keyId == p256KeyId(pub) else { throw MacRefused("unknown_key") }
        guard verifyP256(pub: pub, data: signatureInput(purpose: purpose, signed: e.signed), sig: e.sig) else {
            throw MacRefused("bad_signature")
        }
        do { return try MS.readStrictJSON(e.signed) } catch let r as MS.Refused { throw MacRefused(r.code, r.why) }
    }

    /// Envelope v1 (a workspace's Ed25519 key) + the one key it must be signed with → (signed bytes, signed object).
    static func verifyV1(_ env: Any?, purpose: String, pub: [UInt8]) throws -> ([UInt8], [String: MS.JSON]) {
        let e: MS.Envelope
        do { e = try MS.readEnvelope(env) } catch let r as MS.Refused { throw MacRefused(r.code, r.why) }
        guard e.keyId == MS.keyId(pub) else { throw MacRefused("unknown_key") }
        guard MS.verifyRaw(pub: pub, data: signatureInput(purpose: purpose, signed: e.signed), sig: e.sig) else {
            throw MacRefused("bad_signature")
        }
        do { return (e.signed, try MS.readStrictJSON(e.signed)) } catch let r as MS.Refused { throw MacRefused(r.code, r.why) }
    }

    // MARK: signed calls and the sign-in proof (no prefix)

    static func callText(origin: String, method: String, pathAndQuery: String, body: [UInt8], time: Int64) -> [UInt8] {
        Array("orch-mac-req".utf8) + [0] + Array(origin.utf8) + [0] + Array(method.utf8) + [0] + Array(pathAndQuery.utf8) + [0]
            + Array(hex(sha256(body)).utf8) + [0] + Array(String(time).utf8)
    }

    static func callHeader(origin: String, method: String, pathAndQuery: String, body: [UInt8], time: Int64, key: MacSignKey) throws -> String {
        let sig = try key.sign(callText(origin: origin, method: method, pathAndQuery: pathAndQuery, body: body, time: time))
        return "t=\(time),sig=\(MS.b64urlEncode(sig))"
    }

    static func signinText(origin: String, challenge: String, state: String) -> [UInt8] {
        Array("orch-mac-signin".utf8) + [0] + Array(origin.utf8) + [0] + Array(challenge.utf8) + [0] + Array(state.utf8)
    }

    // MARK: seal-key statements

    static func isUncompressedOnCurve(_ b: [UInt8]) -> Bool {
        b.count == 65 && b[0] == 4 && (try? P256.KeyAgreement.PublicKey(x963Representation: b)) != nil
    }

    /// The Mac's own statement: {"v":1,"device":…,"seal":…,"created_ms":…}, signed for `seal-key`.
    static func macSealStatement(device: String, seal: [UInt8], createdMs: Int64, key: MacSignKey) throws -> [String: Any] {
        let signed = Array("{\"v\":1,\"device\":\(jstr(device)),\"seal\":\(jstr(MS.b64urlEncode(seal))),\"created_ms\":\(createdMs)}".utf8)
        return try envelopeV2(signed: signed, purpose: "seal-key", key: key)
    }

    struct WorkspaceSeal: Equatable {
        let ws: String
        let name: String
        let seal: [UInt8]
        let createdMs: Int64
    }

    /// A workspace's statement, checked against the sign key the person checked (never the relay's word alone).
    static func readWorkspaceSeal(_ env: Any?, ws: String, signKey: [UInt8]) throws -> WorkspaceSeal {
        let (_, m) = try verifyV1(env, purpose: "seal-key", pub: signKey)
        guard Set(m.keys) == ["v", "ws", "name", "seal", "created_ms"], m["v"]?.int == 1 else { throw MacRefused("bad_field", "fields") }
        guard m["ws"]?.string == ws else { throw MacRefused("wrong_sender") }
        guard let name = m["name"]?.string, (1...80).contains(name.count),
              !name.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else { throw MacRefused("bad_field", "name") }
        guard let s = m["seal"]?.string, let seal = MS.b64urlDecodeStrict(s), isUncompressedOnCurve(seal) else {
            throw MacRefused("bad_field", "seal")
        }
        guard let c = m["created_ms"]?.int, c > 0 else { throw MacRefused("bad_field", "created_ms") }
        return WorkspaceSeal(ws: ws, name: name, seal: seal, createdMs: c)
    }

    // MARK: sealing (HPKE base mode, P-256 / HKDF-SHA256 / AES-256-GCM)

    static func info(direction: String, id: String, from: String, to: String, action: String) -> [UInt8] {
        Array("orch-mac-seal-v1".utf8) + [0] + Array(direction.utf8) + [0] + Array(id.utf8) + [0] + Array(from.utf8) + [0]
            + Array(to.utf8) + [0] + Array(action.utf8)
    }

    static func frame(json: [UInt8], file: [UInt8] = []) -> [UInt8] {
        let n = UInt32(json.count)
        return [UInt8(n >> 24), UInt8((n >> 16) & 0xff), UInt8((n >> 8) & 0xff), UInt8(n & 0xff)] + json + file
    }

    static func unframe(_ p: [UInt8]) throws -> (json: [UInt8], file: [UInt8]) {
        guard p.count >= 4 else { throw MacRefused("bad_seal", "short") }
        let n = Int(p[0]) << 24 | Int(p[1]) << 16 | Int(p[2]) << 8 | Int(p[3])
        guard n <= p.count - 4 else { throw MacRefused("bad_seal", "length") }
        return (Array(p[4..<4 + n]), Array(p[(4 + n)...]))
    }

    static func seal(_ plaintext: [UInt8], to recipient: [UInt8], info: [UInt8]) throws -> [UInt8] {
        let pk = try P256.KeyAgreement.PublicKey(x963Representation: recipient)
        var s = try HPKE.Sender(recipientKey: pk, ciphersuite: suite, info: Data(info))
        let ct = try s.seal(Data(plaintext))
        return magic + [UInt8](s.encapsulatedKey) + [UInt8](ct)
    }

    static func open(_ sealed: [UInt8], key: MacSealKey, info: [UInt8]) throws -> [UInt8] {
        guard sealed.count >= 4 + 65 + 16, Array(sealed[0..<4]) == magic else { throw MacRefused("bad_seal", "magic") }
        do {
            return try key.open(enc: Array(sealed[4..<69]), ciphertext: Array(sealed[69...]), info: info)
        } catch {
            throw MacRefused("bad_seal", "does not open")
        }
    }

    // MARK: the key check (crypto.md §4.2)

    static func commit(round: String, macKey: [UInt8], wsKey: [UInt8], nm: [UInt8]) -> [UInt8] {
        sha256(Array("orch-mac-commit-v1".utf8) + Array(round.utf8) + macKey + sha256(wsKey) + nm)
    }

    static func transcript(round: String, wsKey: [UInt8], macKey: [UInt8], nm: [UInt8], nw: [UInt8]) -> [UInt8] {
        sha256(Array("orch-mac-check-v1".utf8) + Array(round.utf8) + wsKey + macKey + nm + nw)
    }

    static func code(_ letter: String, transcript t: [UInt8]) -> String {
        let h = sha256(Array(letter.utf8) + t)
        var v: UInt64 = 0
        for b in h.prefix(8) { v = (v << 8) | UInt64(b) }
        return String(format: "%06llu", v % 1_000_000)
    }

    /// A JSON string literal (compact, what msgsig's strict reader takes).
    static func jstr(_ s: String) -> String {
        var out = "\""
        for u in s.unicodeScalars {
            switch u {
            case "\"": out += "\\\""
            case "\\": out += "\\\\"
            case "\n": out += "\\n"
            case "\r": out += "\\r"
            case "\t": out += "\\t"
            default:
                if u.value < 0x20 { out += String(format: "\\u%04x", u.value) } else { out.unicodeScalars.append(u) }
            }
        }
        return out + "\""
    }
}
