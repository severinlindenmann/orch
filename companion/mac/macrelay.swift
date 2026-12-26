import CryptoKit
import Foundation

// A person's Mac (ORCH-4451): the relay's Mac routes (relay-api.md "A person's Mac"). Every call after sign-in carries
// the device id, the token and a fresh signature of the sign key over method, path, body and time.

struct MacHTTPError: Error, CustomStringConvertible {
    let status: Int
    let code: String
    let message: String
    var description: String { "\(status) \(code)" }
}

/// What a signed-in Mac knows about itself (mac/device.json; the token lives in the Keychain).
struct MacDevice: Codable, Equatable {
    var origin: String  // the relay's public address, no trailing /
    var device: String  // ph_…
    var personId: String
    var personName: String
    var name: String  // this Mac's name as the relay shows it
    var signedIn: Double
    var base: String? = nil  // tests only: where the relay listens when it is not its public address
    var url: String { base ?? origin }
}

/// One workspace the relay offers (GET /v1/computer/places).
struct MacPlace: Equatable {
    var id: String
    var name: String
    var online: Bool
    var ticked: Bool
    var signKey: [UInt8]?  // the workspace's Ed25519 key as the relay says (checked only by the key check)
    var seal: Any?  // the workspace's signed seal statement (envelope) or nil

    static func == (a: MacPlace, b: MacPlace) -> Bool {
        a.id == b.id && a.name == b.name && a.online == b.online && a.ticked == b.ticked && a.signKey == b.signKey
    }

    static func parse(_ o: Any?) -> [MacPlace] {
        guard let d = o as? [String: Any], let items = d["items"] as? [[String: Any]] else { return [] }
        return items.compactMap { i in
            guard let id = i["id"] as? String else { return nil }
            var key: [UInt8]? = nil
            if let k = i["sign_key"] as? [String: Any], (k["alg"] as? String) == "ed25519", let p = k["public_key"] as? String {
                key = MS.b64urlDecodeStrict(p) ?? (Data(base64Encoded: p).map { [UInt8]($0) })
            }
            return MacPlace(id: id, name: i["name"] as? String ?? id, online: i["online"] as? Bool ?? false,
                            ticked: i["ticked"] as? Bool ?? false, signKey: key, seal: i["seal"] is NSNull ? nil : i["seal"])
        }
    }
}

/// Token store: the Keychain (this device only), or a file in test mode.
protocol MacTokenStore {
    func read() -> String?
    func write(_ t: String?)
}

final class KeychainTokenStore: MacTokenStore {
    static let service = "orch Companion mac token"
    func read() -> String? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: Self.service,
                                kSecAttrAccount as String: "token", kSecReturnData as String: true]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let d = out as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
    func write(_ t: String?) {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: Self.service,
                                kSecAttrAccount as String: "token"]
        SecItemDelete(q as CFDictionary)
        guard let t else { return }
        var add = q
        add[kSecValueData as String] = Data(t.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(add as CFDictionary, nil)
    }
}

final class FileTokenStore: MacTokenStore {
    let file: URL
    init(file: URL) { self.file = file }
    func read() -> String? { try? String(contentsOf: file, encoding: .utf8) }
    func write(_ t: String?) {
        guard let t else { try? FileManager.default.removeItem(at: file); return }
        try? t.write(to: file, atomically: true, encoding: .utf8)
        chmod(file.path, 0o600)
    }
}

/// A blob id as the relay makes them (`b_` and 16 of a-z0-9): anything else never goes into a relay address.
func macIsBlobId(_ s: String) -> Bool {
    s.hasPrefix("b_") && s.utf8.count == 18 && s.utf8.dropFirst(2).allSatisfy { (0x61...0x7A).contains($0) || (0x30...0x39).contains($0) }
}

final class MacRelay {
    let keys: MacKeyStore
    let tokens: MacTokenStore
    var device: MacDevice?
    let session: URLSession

    /// Seconds before each further try of an upload or an answer (tests make it short)
    var retryAfter: [Double] = [1, 3, 5]

    init(keys: MacKeyStore, tokens: MacTokenStore, device: MacDevice?) {
        self.keys = keys
        self.tokens = tokens
        self.device = device
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 40
        c.httpAdditionalHeaders = ["X-Orch-Version": "companion-\(version)"]
        c.protocolClasses = MacRelay.testProtocols + (c.protocolClasses ?? [])
        session = URLSession(configuration: c)
    }
    /// `--mac-selftest` answers for the relay; empty in the app
    static var testProtocols: [AnyClass] = []

    static func origin(_ s: String) -> String? {
        var t = s.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.contains("://") { t = "https://" + t }
        while t.hasSuffix("/") { t.removeLast() }
        guard let u = URL(string: t), let scheme = u.scheme, let host = u.host, !host.isEmpty, u.path.isEmpty,
              scheme == "https" || (scheme == "http" && (host == "127.0.0.1" || host == "localhost")) else { return nil }
        return t
    }

    // MARK: plain calls

    private func call(_ origin: String, _ method: String, _ path: String, body: [UInt8]? = nil, signed: Bool,
                      contentType: String = "application/json", base: String? = nil) async throws -> (Int, Data) {
        guard let url = URL(string: (base ?? origin) + path) else { throw MacHTTPError(status: 0, code: "bad_address", message: "") }
        var r = URLRequest(url: url)
        r.httpMethod = method
        if let body {
            r.httpBody = Data(body)
            r.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        if signed {
            guard let d = device, let tok = tokens.read() else { throw MacHTTPError(status: 401, code: "signed_out", message: "") }
            r.setValue(d.device, forHTTPHeaderField: "X-Orch-Computer")
            r.setValue("Bearer " + tok, forHTTPHeaderField: "Authorization")
            let t = Int64(Date().timeIntervalSince1970)
            r.setValue(try MacCrypto.callHeader(origin: origin, method: method, pathAndQuery: path, body: body ?? [], time: t,
                                                key: try keys.signKey()), forHTTPHeaderField: "X-Orch-Mac-Sig")
        }
        let (data, resp) = try await session.data(for: r)
        return ((resp as? HTTPURLResponse)?.statusCode ?? 0, data)
    }

    private func json(_ o: Any) -> [UInt8] { [UInt8]((try? JSONSerialization.data(withJSONObject: o)) ?? Data()) }

    private func fail(_ status: Int, _ data: Data) -> MacHTTPError {
        let o = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
        return MacHTTPError(status: status, code: o?["error"] as? String ?? "http_\(status)", message: o?["message"] as? String ?? "")
    }

    /// A signed call that wants a JSON object back with one of `ok` statuses.
    func signed(_ method: String, _ path: String, _ body: Any? = nil, ok: Set<Int> = [200, 201]) async throws -> [String: Any] {
        guard let d = device else { throw MacHTTPError(status: 401, code: "signed_out", message: "") }
        let (s, data) = try await call(d.origin, method, path, body: body.map(json), signed: true, base: d.base)
        guard ok.contains(s) else { throw fail(s, data) }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
    }

    // MARK: sign-in (relay-signin.md "A Mac signs in")

    struct SignInStart {
        let origin: String
        let url: URL
        let verifier: String
        let state: String
        var base: String? = nil
    }

    func startSignIn(origin: String, name: String, base: String? = nil) async throws -> SignInStart {
        let key = try keys.signKey()
        let verifier = MS.b64urlEncode(MacCrypto.random32())
        let challenge = MS.b64urlEncode(MacCrypto.sha256(Array(verifier.utf8)))
        let state = MS.b64urlEncode(Array(MacCrypto.random32().prefix(16)))
        let proof = try key.sign(MacCrypto.signinText(origin: origin, challenge: challenge, state: state))
        let body: [String: Any] = ["code_challenge": challenge, "code_challenge_method": "S256", "state": state, "name": name,
                                   "sign_key": MS.b64urlEncode(key.publicKey), "proof": MS.b64urlEncode(proof)]
        let (s, data) = try await call(origin, "POST", "/v1/computer/signin", body: json(body), signed: false, base: base)
        guard s == 201, let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let u = o["url"] as? String,
              let url = URL(string: u) else { throw fail(s, data) }
        return SignInStart(origin: origin, url: url, verifier: verifier, state: state, base: base)
    }

    /// The callback `orch-companion://signin/back?code=…&state=…` → the device. Sends the seal statement right after.
    /// `known` gets the device id before anything else can fail or use it.
    func finishSignIn(_ start: SignInStart, callback: URL, name: String, known: @MainActor (String) -> Void = { _ in }) async throws -> MacDevice {
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        guard callback.scheme == "orch-companion", items.first(where: { $0.name == "state" })?.value == start.state,
              let code = items.first(where: { $0.name == "code" })?.value else {
            throw MacHTTPError(status: 400, code: "invalid_grant", message: "the sign-in did not come back right")
        }
        let (s, data) = try await call(start.origin, "POST", "/v1/computer/token", body: json(["code": code, "code_verifier": start.verifier]),
                                       signed: false, base: start.base)
        guard s == 200, let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any], let dev = o["device"] as? String,
              let tok = o["token"] as? String, let p = o["person"] as? [String: Any] else { throw fail(s, data) }
        await known(dev)
        tokens.write(tok)
        let d = MacDevice(origin: start.origin, device: dev, personId: p["id"] as? String ?? "", personName: p["name"] as? String ?? "",
                          name: name, signedIn: Date().timeIntervalSince1970, base: start.base)
        device = d
        try await sendSealKey()
        return d
    }

    func sendSealKey() async throws {
        guard let d = device else { return }
        let st = try MacCrypto.macSealStatement(device: d.device, seal: try keys.sealKey().publicKey,
                                                createdMs: Int64(Date().timeIntervalSince1970 * 1000), key: try keys.signKey())
        _ = try await signed("PUT", "/v1/computer/seal-key", ["envelope": st], ok: [200, 201, 409])
    }

    func signOut() async {
        _ = try? await signed("POST", "/v1/computer/signout", nil, ok: [204])
        tokens.write(nil)
        device = nil
    }

    // MARK: the Mac side

    func places() async throws -> [MacPlace] { MacPlace.parse(try await signed("GET", "/v1/computer/places")) }

    func tick(_ ids: [String]) async throws { _ = try await signed("PUT", "/v1/computer/workspaces", ["items": ids]) }

    func ack(_ id: String) async throws -> Bool {
        do {
            _ = try await signed("POST", "/v1/computer/ack", ["id": id])
            return true
        } catch let e as MacHTTPError where e.status == 410 || e.status == 404 {
            return false
        }
    }

    /// Post a signed result or check step: the final bytes are made once and sent again unchanged on a retry.
    func post(envelope: [String: Any]) async throws {
        try await again { _ = try await self.signed("POST", "/v1/computer/results", ["envelope": envelope], ok: [200, 201]) }
    }

    /// Up to four tries: only when the relay gave no answer or a passing refusal (busy, down).
    private func again<T>(_ go: () async throws -> T) async throws -> T {
        var tries = retryAfter.makeIterator()
        while true {
            do {
                return try await go()
            } catch let e as MacHTTPError where e.status >= 400 && e.status < 500 && e.status != 429 && e.status != 401 {
                throw e
            } catch {
                guard let wait = tries.next() else { throw error }
                try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            }
        }
    }

    /// The same sealed bytes on every try; a file that arrived twice is dropped by the relay after an hour.
    func upload(_ sealed: [UInt8]) async throws -> [String: Any] { try await again { try await self.uploadOnce(sealed) } }

    private func uploadOnce(_ sealed: [UInt8]) async throws -> [String: Any] {
        guard let d = device else { throw MacHTTPError(status: 401, code: "signed_out", message: "") }
        let (s, data) = try await call(d.origin, "POST", "/v1/computer/blobs", body: sealed, signed: true, contentType: "application/octet-stream", base: d.base)
        guard s == 201, let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw fail(s, data) }
        return o
    }

    func blob(_ id: String) async throws -> [UInt8] {
        guard macIsBlobId(id) else { throw MacHTTPError(status: 0, code: "bad_blob_id", message: "") }
        guard let d = device else { throw MacHTTPError(status: 401, code: "signed_out", message: "") }
        let (s, data) = try await call(d.origin, "GET", "/v1/computer/blobs/" + id, signed: true, base: d.base)
        guard s == 200 else { throw fail(s, data) }
        return [UInt8](data)
    }

    // MARK: the stream

    /// One event of `GET /v1/computer/live`.
    struct Event {
        var id: String?
        var event: String
        var data: String
    }

    /// Opens the stream and calls `on` for each event until it ends (throws on an HTTP error).
    func live(lastEventId: String?, on: @escaping (Event) async -> Void) async throws {
        guard let d = device, let tok = tokens.read(), let url = URL(string: d.url + "/v1/computer/live") else {
            throw MacHTTPError(status: 401, code: "signed_out", message: "")
        }
        var r = URLRequest(url: url)
        r.timeoutInterval = 90  // a ping comes every 25 s
        r.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        r.setValue(d.device, forHTTPHeaderField: "X-Orch-Computer")
        r.setValue("Bearer " + tok, forHTTPHeaderField: "Authorization")
        if let lastEventId { r.setValue(lastEventId, forHTTPHeaderField: "Last-Event-ID") }
        r.setValue(try MacCrypto.callHeader(origin: d.origin, method: "GET", pathAndQuery: "/v1/computer/live", body: [],
                                            time: Int64(Date().timeIntervalSince1970), key: try keys.signKey()), forHTTPHeaderField: "X-Orch-Mac-Sig")
        let (bytes, resp) = try await session.bytes(for: r)
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else {
            var data = Data()
            for try await b in bytes { data.append(b); if data.count > 4096 { break } }
            throw fail(status, data)
        }
        var cur = Event(id: nil, event: "message", data: "")
        var hasData = false
        for try await line in bytes.lines {
            // `lines` drops empty lines, so an event ends at the next field line of a new event or a comment
            if line.hasPrefix(":") { continue }
            let (field, value) = MacRelay.field(line)
            if field == "event" || (field == "id" && hasData) {
                if hasData { await on(cur); cur = Event(id: nil, event: "message", data: ""); hasData = false }
            }
            switch field {
            case "event": cur.event = value
            case "id": cur.id = value
            case "data":
                cur.data += (cur.data.isEmpty ? "" : "\n") + value
                hasData = true
                // the relay sends each event's data on one line: hand it on at once
                await on(cur)
                cur = Event(id: nil, event: "message", data: "")
                hasData = false
            default: break
            }
        }
    }

    static func field(_ line: String) -> (String, String) {
        guard let i = line.firstIndex(of: ":") else { return (line, "") }
        var v = String(line[line.index(after: i)...])
        if v.hasPrefix(" ") { v.removeFirst() }
        return (String(line[..<i]), v)
    }
}
