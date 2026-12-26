// orch Companion's own transcription service (ORCH-3045, owner 4 Dec 2026: "only our transcription service,
// address and key entered once in the Companion"). With it, orch Companion makes transcripts with no workspace at
// all; a workspace that hands over its own service (wanted file) still decides for the calls made for it.
//
//   the Mac Keychain     one item (service "orch Companion transcription", account "service") holding the address
//                        and the key together, so a key only ever goes to the address it was saved with
//   <home>/service.json  {"v":1,"url":"https://…"} (0600): a copy of the address for showing it, never trusted
//   tests (--headless with ORCH_COMPANION_TEST_KEYS) keep the item as the file <keys>/transcription
//
// Rules for the address: https (http only to this Mac itself), a host, no user, query or fragment; the key is an
// orch transcription key (ort_ and 43 more characters), as a workspace hands it over.

import Foundation
import Security

/// The address as orch Companion keeps it, or why it cannot be used (pure, checked by --selftest).
func ownServiceAddress(_ raw: String) -> (url: String?, problem: String?) {
    let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !s.isEmpty else { return (nil, "Enter the address of the transcription service.") }
    guard let u = URL(string: s), let typed = u.scheme, let host = u.host, !host.isEmpty else {
        return (nil, "This is not an address. It looks like https://transcription.example.org")
    }
    guard u.user == nil, u.password == nil, u.query == nil, u.fragment == nil else {
        return (nil, "Enter the address only, without a name, ? or #.")
    }
    // "HTTPS://" as a phone keyboard writes it is the same address: kept with a small https
    let scheme = typed.lowercased()
    let local = ["localhost", "127.0.0.1", "::1"].contains(host.lowercased())
    guard scheme == "https" || (scheme == "http" && local) else {
        return (nil, "The address must start with https:// so the audio is sent encrypted.")
    }
    let kept = scheme + s.dropFirst(typed.count)
    return (kept.hasSuffix("/") ? String(kept.dropLast()) : kept, nil)
}

/// The same scheme, host and port (case does not matter): the one place a saved key may go.
func sameOrigin(_ a: String, _ b: String) -> Bool {
    guard let x = URLComponents(string: a), let y = URLComponents(string: b), let hx = x.host, let hy = y.host
    else { return false }
    return x.scheme?.lowercased() == y.scheme?.lowercased() && hx.lowercased() == hy.lowercased() && x.port == y.port
}

func ownServiceKeyOK(_ k: String) -> Bool {
    let t = k.trimmingCharacters(in: .whitespacesAndNewlines)
    return t.hasPrefix("ort_") && t.count == 47 && !t.contains(where: { $0.isWhitespace })
}

final class OwnService {
    let home: URL
    let testKeys: URL?
    init(home: URL, testKeys: URL? = nil) { self.home = home; self.testKeys = testKeys }

    private var file: URL { home.appendingPathComponent("service.json") }
    private let kcService = "orch Companion transcription"

    /// The address for showing it (Settings): read from service.json only, never the Keychain (main thread safe).
    var address: String? {
        guard let d = try? Data(contentsOf: file), d.count < 4096,
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any], (o["v"] as? Int) == 1,
              let u = o["url"] as? String else { return nil }
        return ownServiceAddress(u).url
    }

    /// The service to use, or nil while none is set. The Keychain item holds address and key together, so a
    /// key is only ever sent to the address it was saved with. Reads the Keychain: call it off the main thread.
    func load() -> Service? {
        guard let d = readItem(), d.count < 4096,
              let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              let raw = o["url"] as? String, let u = ownServiceAddress(raw).url,
              let k = o["key"] as? String, ownServiceKeyOK(k) else { return nil }
        return Service(url: u, token: k)
    }

    /// Saves the address and (when given) the key. Returns the words to show when something is wrong; then
    /// nothing changed. An empty key keeps the saved one only for the same host: a key never goes to an address
    /// it was not saved with (ORCH-3829).
    func save(address raw: String, key: String?) -> String? {
        let a = ownServiceAddress(raw)
        guard let u = a.url else { return a.problem }
        var k = key?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if k.isEmpty {
            guard let old = load() else { return "Enter the key of the transcription service." }
            guard sameOrigin(old.url, u) else { return "A new address needs its key. Enter the key for this service." }
            k = old.token
        }
        guard ownServiceKeyOK(k) else { return "This is not a transcription key. It starts with ort_." }
        guard let item = try? JSONSerialization.data(withJSONObject: ["url": u, "key": k], options: [.sortedKeys]),
              writeItem(item) else { return "The key could not be kept in the Keychain." }
        try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true,
                                                 attributes: [.posixPermissions: 0o700])
        if let d = try? JSONSerialization.data(withJSONObject: ["v": 1, "url": u], options: [.sortedKeys]) {
            _ = writePrivate(home, "service.json", d)  // only for showing it; the Keychain item decides
        }
        return nil
    }

    func remove() {
        try? FileManager.default.removeItem(at: file)
        if let t = testKeys { try? FileManager.default.removeItem(at: t.appendingPathComponent("transcription")) }
        else { SecItemDelete(query() as CFDictionary) }
    }

    private func query() -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: kcService,
         kSecAttrAccount as String: "service"]
    }

    private func readItem() -> Data? {
        if let t = testKeys { return try? Data(contentsOf: t.appendingPathComponent("transcription")) }
        var q = query()
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess else { return nil }
        return out as? Data
    }

    /// Replaces the item in one step: an update when one exists, else an add (the old one is never deleted
    /// first, so a failure keeps the working setting).
    private func writeItem(_ d: Data) -> Bool {
        if let t = testKeys {
            try? FileManager.default.createDirectory(at: t, withIntermediateDirectories: true)
            return writePrivate(t, "transcription", d)
        }
        let set: [String: Any] = [kSecValueData as String: d,
                                  kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly]
        let st = SecItemUpdate(query() as CFDictionary, set as CFDictionary)
        if st == errSecSuccess { return true }
        guard st == errSecItemNotFound else { return false }
        var q = query()
        for (k, v) in set { q[k] = v }
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }
}

/// Which service makes the transcript of one recording (pure, checked by --selftest).
/// `forWs`: the workspaces it was made for; `picked`: the person's pick; `services`: what each workspace hands
/// over; `own`: orch Companion's own setting. A recording for no workspace uses the own one. A recording for
/// workspaces uses theirs; only when none of them hands one over, the own one.
enum ServiceChoice: Equatable {
    case use(Service)
    case waitPick, waitWorkspace, none, differ
}

func chooseService(forWs: [String], picked: [String]?, services: [String: Service], own: Service?,
                   asleep: Set<String> = []) -> ServiceChoice {
    if forWs.isEmpty { return own.map { .use($0) } ?? .none }
    guard let picked = picked ?? (forWs.count == 1 ? forWs : nil) else { return .waitPick }
    let chosen = forWs.filter { picked.contains($0) }
    // One of them has a service but is not running now: wait for it; another one's service never gets its call.
    if chosen.contains(where: { services[$0] == nil && asleep.contains($0) }) { return .waitWorkspace }
    let candidates = chosen.compactMap { services[$0] }
    guard let svc = candidates.first else {
        // A workspace that has a service but is not running now: wait for it, never send its call elsewhere.
        if chosen.contains(where: asleep.contains) { return .waitWorkspace }
        return own.map { .use($0) } ?? .none
    }
    if candidates.contains(where: { $0 != svc }) { return .differ }
    return .use(svc)
}

func ownServiceSelftest() -> Int {
    var failed = 0
    func check(_ ok: Bool, _ what: String) { if !ok { failed += 1; print("FAIL \(what)") } }
    check(ownServiceAddress("https://t.example.org/").url == "https://t.example.org", "https address kept, / dropped")
    check(ownServiceAddress("http://t.example.org").url == nil, "plain http refused")
    check(ownServiceAddress("HTTPS://T.example.org/").url == "https://T.example.org"
          && ownServiceAddress("Http://LOCALHOST:8104").url == "http://LOCALHOST:8104"
          && ownServiceAddress("HTTP://t.example.org").url == nil,
          "an address typed with capital letters is the same address")
    check(ownServiceAddress("http://127.0.0.1:8080").url != nil, "http to this Mac allowed")
    check(ownServiceAddress("https://a:b@t.example.org").url == nil, "a name in the address refused")
    check(ownServiceAddress("https://t.example.org?x=1").url == nil, "a query refused")
    check(ownServiceAddress("").problem != nil, "empty address asks for one")
    let key = "ort_" + String(repeating: "a", count: 43)
    check(ownServiceKeyOK(key) && !ownServiceKeyOK("ort_short") && !ownServiceKeyOK("x" + key.dropFirst()), "key form")
    let own = Service(url: "https://own", token: key)
    let ws = Service(url: "https://ws", token: key)
    let other = Service(url: "https://other", token: key)
    check(chooseService(forWs: [], picked: nil, services: [:], own: own) == .use(own), "no workspace: own service")
    check(chooseService(forWs: [], picked: nil, services: [:], own: nil) == .none, "no workspace, no own: waits")
    check(chooseService(forWs: ["a"], picked: nil, services: ["a": ws], own: own) == .use(ws), "workspace's own wins")
    check(chooseService(forWs: ["a"], picked: nil, services: [:], own: own) == .use(own), "workspace hands none: own")
    check(chooseService(forWs: ["a"], picked: nil, services: [:], own: own, asleep: ["a"]) == .waitWorkspace,
          "a workspace with a service that is not running now: wait, never the own one")
    check(chooseService(forWs: ["a", "b"], picked: nil, services: ["a": ws], own: own) == .waitPick, "several: pick")
    check(chooseService(forWs: ["a", "b"], picked: ["a", "b"], services: ["a": ws], own: own, asleep: ["b"]) == .waitWorkspace,
          "one picked workspace asleep: wait for it, the other's service never gets its call (ORCH-3432)")
    check(chooseService(forWs: ["a", "b"], picked: ["a", "b"], services: ["a": ws, "b": other], own: own) == .differ,
          "different services never chosen by order")
    // the store, in a temp folder (never the Keychain)
    let dir = FileManager.default.temporaryDirectory.appendingPathComponent("own-\(UUID().uuidString)")
    let s = OwnService(home: dir, testKeys: dir.appendingPathComponent("keys"))
    check(s.save(address: "https://t.example.org", key: nil) != nil && s.address == nil, "no key: refused, nothing saved")
    check(s.save(address: "https://t.example.org", key: key) == nil && s.load() == Service(url: "https://t.example.org", token: key),
          "saved and read back")
    check(s.save(address: "https://u.example.org", key: "") != nil && s.load() == Service(url: "https://t.example.org", token: key),
          "another host with no key: refused, the key never goes to it")
    check(s.save(address: "https://T.example.org/v1", key: "") == nil && s.load() == Service(url: "https://T.example.org/v1", token: key),
          "the same host, key kept")
    check(s.save(address: "https://u.example.org", key: key) == nil && s.load() == Service(url: "https://u.example.org", token: key),
          "another host with its key: saved")
    check(s.save(address: "https://v.example.org", key: "ort_bad") != nil && s.load()?.url == "https://u.example.org",
          "a bad key changes nothing")
    check(!sameOrigin("https://a.example.org", "https://a.example.org:8443") && !sameOrigin("http://a", "https://a"),
          "another port or scheme is another address")
    s.remove()
    check(s.load() == nil, "removed")
    try? FileManager.default.removeItem(at: dir)
    print(failed == 0 ? "ok   orch Companion's own transcription service" : "FAIL own service")
    return failed
}
