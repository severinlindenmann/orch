import CryptoKit
import Foundation

// The Mac part against a relay played here (part of `--mac-selftest`, ORCH-4851): no network, no card on the screen,
// no event listened to or posted. Two workspaces send sealed, signed requests; the test reads the signed answers.

/// The relay's Mac routes, answered inside the process.
final class TestRelay: URLProtocol {
    static let origin = "https://relay.selftest"
    static var reach: [String] = []  // the workspaces in reach
    static var sent: [[String]] = []  // every list of ticks the relay took
    static var results: [[String: Any]] = []  // the signed objects of the answers
    static var uploads = 0
    static var failUploads = 0
    static var failSealKey = false
    static var nextDevice = "ph_first00001"

    override class func canInit(with request: URLRequest) -> Bool { request.url?.absoluteString.hasPrefix(origin) == true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        let body = Self.body(request)
        DispatchQueue.main.async { [self] in
            let (status, o) = Self.answer(request.httpMethod ?? "", request.url?.path ?? "", body)
            let r = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: r, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: (try? JSONSerialization.data(withJSONObject: o)) ?? Data())
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private static func body(_ r: URLRequest) -> Data {
        if let b = r.httpBody { return b }
        guard let s = r.httpBodyStream else { return Data() }
        s.open()
        defer { s.close() }
        var out = Data()
        var buf = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = s.read(&buf, maxLength: buf.count)
            if n <= 0 { return out }
            out.append(buf, count: n)
        }
    }

    private static func answer(_ method: String, _ path: String, _ body: Data) -> (Int, [String: Any]) {
        let o = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] ?? [:]
        switch (method, path) {
        case ("PUT", "/v1/computer/workspaces"):
            let items = o["items"] as? [String] ?? []
            // as relay/src/mac.rs `tick`: one workspace out of reach refuses the whole list
            guard items.allSatisfy(reach.contains) else { return (403, ["error": "not_reachable"]) }
            sent.append(items)
            return (200, ["items": items])
        case ("POST", "/v1/computer/ack"): return (200, ["status": "taken"])
        case ("POST", "/v1/computer/blobs"):
            uploads += 1
            if failUploads > 0 { failUploads -= 1; return (503, ["error": "busy"]) }
            return (201, ["blob_id": "b_selftest", "size": body.count])
        case ("POST", "/v1/computer/results"):
            if let e = o["envelope"] as? [String: Any], let s = e["signed"] as? String, let b = MS.b64urlDecodeStrict(s),
               let m = try? JSONSerialization.jsonObject(with: Data(b)) as? [String: Any] { results.append(m) }
            return (201, ["status": "stored"])
        case ("POST", "/v1/computer/signin"): 
            TestSignIn.state = o["state"] as? String ?? ""
            return (201, ["url": origin + "/signin/sf_1"])
        case ("POST", "/v1/computer/token"): return (200, ["device": nextDevice, "token": "mc_test", "person": ["id": "rp_1", "name": "Anna"]])
        case ("PUT", "/v1/computer/seal-key"): return failSealKey ? (503, ["error": "busy"]) : (201, [:])
        case ("POST", "/v1/computer/signout"): return (204, [:])
        default: return (404, ["error": "not_found"])
        }
    }
}

/// A workspace the person checked: its keys and what it sends.
private struct TestWorkspace {
    let id: String
    let sign = Curve25519.Signing.PrivateKey()
    let seal = P256.KeyAgreement.PrivateKey()
    var pub: [UInt8] { [UInt8](sign.publicKey.rawRepresentation) }

    var checked: MacChecked {
        MacChecked(ws: id, key: MS.b64urlEncode(pub), short: MacCrypto.shortFingerprint(ed25519: pub), name: id, checked: 1,
                   sealCreated: 1, seal: MS.b64urlEncode([UInt8](seal.publicKey.x963Representation)))
    }

    func place(ticked: Bool) -> MacPlace { MacPlace(id: id, name: id, online: true, ticked: ticked, signKey: pub, seal: nil) }

    /// A request as the relay's stream hands it over: (id, event).
    @MainActor func ask(_ link: MacLink, _ action: String, _ args: String = "{}", ticket: String = "t_offer1") throws -> (String, MacRelay.Event) {
        let mq = MacCrypto.newId("mq_"), device = link.device!.device
        let inner = "{\"v\":1,\"ticket\":{\"id\":\"\(ticket)\",\"title\":\"Offer\"},\"run\":\"r_run1\",\"args\":\(args)}"
        let sealed = try MacCrypto.seal(MacCrypto.frame(json: Array(inner.utf8)), to: try link.relay.keys.sealKey().publicKey,
                                        info: MacCrypto.info(direction: "req", id: mq, from: id, to: device, action: action))
        let ms = Int64(Date().timeIntervalSince1970 * 1000)
        let signed = Array(("{\"v\":1,\"id\":\"\(mq)\",\"from\":\"\(id)\",\"to\":\"\(device)\",\"type\":\"mac\",\"action\":\"\(action)\","
            + "\"created_ms\":\(ms),\"expires_ms\":\(ms + 120_000),\"sealed\":{\"inline\":\"\(MS.b64urlEncode(sealed))\"}}").utf8)
        let sig = [UInt8](try sign.signature(for: Data(MacCrypto.signatureInput(purpose: "msg", signed: signed))))
        let env: [String: Any] = ["sig_v": 1, "key_id": MS.keyId(pub), "signed": MS.b64urlEncode(signed), "sig": MS.b64urlEncode(sig)]
        let d = try JSONSerialization.data(withJSONObject: ["id": mq, "from": id, "action": action, "envelope": env])
        return (mq, MacRelay.Event(id: nil, event: "mac", data: String(decoding: d, as: UTF8.self)))
    }
}

private final class TestActions: MacActionHandler {
    var ran: [String] = []
    var file: [UInt8] = []
    func preview(_ r: MacRequest) async -> [UInt8]? { nil }
    func run(_ r: MacRequest) async -> MacActionResult {
        ran.append(r.action)
        return MacActionResult(status: "done", json: Array("{\"opened\":true}".utf8), file: file)
    }
}

/// Runs the async test on the main thread's run loop; a step that never ends fails after a minute.
func macLinkSelftest(_ check: @escaping (Bool, String) -> Void) {
    var over = false
    Task { @MainActor in
        do { try await macLinkCases(check) } catch { check(false, "link: \(error)") }
        over = true
    }
    let end = Date().addingTimeInterval(60)
    while !over && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
    check(over, "link: the test ended (nothing waits for an open card)")
}

@MainActor
private func macLinkCases(_ check: (Bool, String) -> Void) async throws {
    let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("orch-maclink-" + UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: tmp) }
    MacRelay.testProtocols = [TestRelay.self]
    defer { MacRelay.testProtocols = [] }
    let a = TestWorkspace(id: "ws_aaaaaaaaaa"), b = TestWorkspace(id: "ws_bbbbbbbbbb"), old = TestWorkspace(id: "ws_oooooooooo")
    let keys = FileMacKeyStore(dir: tmp.appendingPathComponent("keys")), tokens = FileTokenStore(file: tmp.appendingPathComponent("keys/token"))
    _ = try keys.signKey()
    tokens.write("mc_test")
    let files = MacFiles(home: tmp)
    files.write("device.json", MacDevice(origin: TestRelay.origin, device: "ph_first00001", personId: "rp_1", personName: "Anna", name: "Mac", signedIn: 1))
    files.write("checked.json", [a.id: a.checked, b.id: b.checked, old.id: old.checked])
    files.write("ticked.json", [old.id, a.id])
    let link = MacLink(home: tmp, keys: keys, tokens: tokens)
    link.relay.retryAfter = [0, 0, 0]
    let actions = TestActions()
    link.actions = actions
    var shown: [String: MacAsk] = [:]
    var closed: [String] = []
    link.showCard = { ask, _ in shown[ask.request] = ask }
    link.closeCard = { closed.append($0) }

    func until(_ what: String, _ ok: () -> Bool) async {
        for _ in 0..<500 where !ok() { try? await Task.sleep(nanoseconds: 10_000_000) }
        check(ok(), "link: " + what)
    }
    func result(_ mq: String) -> [String: Any]? { TestRelay.results.first { $0["reply_to"] as? String == mq } }
    func status(_ mq: String) -> String { result(mq)?["status"] as? String ?? "" }
    func reason(_ mq: String) -> String { result(mq)?["reason"] as? String ?? "" }
    func send(_ w: TestWorkspace, _ action: String, _ args: String = "{}") async throws -> String {
        let (id, ev) = try w.ask(link, action, args)
        await link.handle(ev)
        return id
    }

    // ticks: one workspace out of reach does not stop the others
    TestRelay.reach = [a.id, b.id]
    link.takePlaces([a.place(ticked: true), b.place(ticked: false)])
    check(await link.tick(b.id) == nil, "link: ticking works while another ticked workspace is out of reach")
    check(TestRelay.sent.last == [a.id, b.id] && link.ticked == [old.id, a.id, b.id], "link: only workspaces in reach are sent: \(TestRelay.sent)")
    await link.untick(a.id)
    check(TestRelay.sent.last == [b.id] && link.ticked == [old.id, b.id], "link: unticking works too")
    let slow = Task { await link.tick(a.id) }
    await Task.yield()  // the tick is on its way to the relay
    await link.untick(a.id)
    check(await slow.value != nil && !link.ticked.contains(a.id), "link: an untick while a tick is on its way wins")
    await until("the relay has the untick too") { TestRelay.sent.last == [b.id] }
    TestRelay.reach = [a.id, b.id, old.id]
    link.takePlaces([a.place(ticked: false), b.place(ticked: true), old.place(ticked: false)])
    await until("a ticked workspace that is back in reach is ticked at the relay again") { TestRelay.sent.last == [old.id, b.id] }
    check(await link.tick(a.id) == nil, "link: ticked again")

    // an open card: a status of another workspace and a cancel come through
    let read = "{\"folder\":\"f_x\",\"path\":\"a.pdf\"}"
    let q1 = try await send(a, "mac.files_read", read)
    await until("the card is open") { shown[q1] != nil && link.openCards == 1 }
    let q2 = try await send(b, "mac.status")
    await until("another workspace's status is answered while a card is open") { status(q2) == "done" }
    check(status(q1).isEmpty && link.openCards == 1, "link: the card is still open")
    _ = try await send(b, "mac.cancel", "{\"request\":\"\(q1)\"}")
    check(link.openCards == 1, "link: only the workspace that asked may cancel")
    _ = try await send(a, "mac.cancel", "{\"request\":\"\(q1)\"}")
    await until("a cancel closes the card") { status(q1) == "cancelled" && link.openCards == 0 && closed.contains(q1) }
    var three: [String] = []
    for _ in 0..<3 { three.append(try await send(a, "mac.files_read", read)) }
    await until("three cards at once") { link.openCards == 3 }
    let q4 = try await send(b, "mac.files_read", read)
    await until("a fourth card is refused as busy") { status(q4) == "refused" && reason(q4) == "busy" }
    // what the person turned off while the card was open stays off
    link.setRule("files_read", .off)
    link.answerCard(three[0], .always)
    await until("Allow after the rule went Off runs nothing") { status(three[0]) == "refused" && reason(three[0]) == "off" }
    link.setRule("files_read", .ask)
    await link.untick(a.id)
    await until("an untick ends the open cards") { status(three[1]) == "cancelled" || link.openCards == 0 }
    check(actions.ran.isEmpty && link.validGrants().isEmpty, "link: nothing ran and nothing is always allowed")
    _ = await link.tick(a.id)

    // open a file or app: named on the card, Always is for that one only
    let edit = "{\"app\":\"com.apple.TextEdit\"}"
    let o1 = try await send(a, "mac.open_file", edit)
    await until("the open card") { shown[o1] != nil }
    if let c = shown[o1] {
        check(c.what.hasPrefix("TextEdit (") && macCardQuestion(c) == "Open an app on this Mac?" && macCardRows(c).contains { $0.0 == "App" && $0.1 == c.what },
              "link: the card names the app: \(c.what)")
    }
    link.answerCard(o1, .always)
    await until("the app opened") { status(o1) == "done" }
    let o2 = try await send(a, "mac.open_file", edit)
    await until("the same app again needs no card") { status(o2) == "done" && result(o2)?["decided"] as? String == "always" }
    let o3 = try await send(a, "mac.open_file", "{\"app\":\"com.apple.Preview\"}")
    await until("another app asks again") { shown[o3] != nil }
    link.answerCard(o3, .no)
    link.putPath = { $0 == "p_1" ? "/Users/x/Downloads/From orch/Offer.pdf" : nil }
    let o4 = try await send(a, "mac.open_file", "{\"put_id\":\"p_1\"}")
    await until("a put file is named") { shown[o4]?.what == "Downloads › From orch › Offer.pdf" }
    link.answerCard(o4, .no)

    // a result file: tried again, then answered as failed
    actions.file = [UInt8](repeating: 7, count: 70_000)
    link.setRule("whats_open", .allowed)
    (TestRelay.failUploads, TestRelay.uploads) = (2, 0)
    let u1 = try await send(b, "mac.whats_open")
    await until("an upload that failed twice is tried again") { status(u1) == "done" && TestRelay.uploads == 3 }
    (TestRelay.failUploads, TestRelay.uploads) = (99, 0)
    link.setRule("open_url", .allowed)
    let u2 = try await send(a, "mac.status")
    await until("status") { status(u2) == "done" }
    let u3 = try await send(a, "mac.open_url", "{\"url\":\"https://example.com/\"}")
    await until("an upload that keeps failing is answered as failed") { status(u3) == "failed" && reason(u3) == "upload_failed" }
    check(TestRelay.uploads == 4 && link.files.activity().last?.outcome == "failed", "link: four tries, and Activity says it failed")
    TestRelay.failUploads = 0

    // a session: Finder in front has its own reason
    var front = "com.apple.finder", watching = true
    link.sys = MacSystem(screenClosed: { false }, trusted: { true }, frontBundle: { front }, beginWatch: { _ in watching }, endWatch: { _ in },
                         keepClipboard: { _ in }, putBackClipboard: { _ in }, opensWeb: { _ in false })
    link.signReady = true
    link.setRule("control", .ask)
    func session() async throws -> String {
        let id = try await send(a, "mac.session", "{\"minutes\":5,\"apps\":[\"com.apple.TextEdit\"]}")
        await until("the session card") { shown[id] != nil }
        link.answerCard(id, .once)
        await until("the session is answered") { !status(id).isEmpty }
        return id
    }
    let s1 = try await session()
    check(reason(s1) == "front_never_listed" && link.session.running == nil, "link: Finder in front: \(reason(s1))")
    (front, watching) = ("com.apple.TextEdit", false)
    let s2 = try await session()
    check(reason(s2) == "no_listener", "link: an input that cannot be watched: \(reason(s2))")
    watching = true
    let s3 = try await session()
    check(status(s3) == "done" && link.session.running != nil, "link: the session runs")

    // sign out, then in: the same person keeps ticks and checks, another one starts with none
    func signIn() async -> String? {
        await link.signIn(origin: TestRelay.origin, name: "Mac") { _ in
            // the state is in the start call; the fake page hands back whatever the app expects
            URL(string: "orch-companion://signin/back?code=c&state=\(TestSignIn.state)")!
        }
    }
    await link.signOut()
    check(link.session.running == nil && link.openCards == 0, "link: a sign-out ends the session and the cards")
    check(await signIn() == nil && link.ticked.contains(a.id) && link.checked[a.id] != nil && !link.validGrants().isEmpty,
          "link: the same person keeps ticks, checks and Always")
    await link.signOut()
    TestRelay.nextDevice = "ph_second0002"
    TestRelay.failSealKey = true  // also when the sign-in breaks right after the token
    _ = await signIn()
    check(link.ticked.isEmpty && link.checked.isEmpty && link.validGrants().isEmpty, "link: another person starts with no tick, check or Always")
    TestRelay.failSealKey = false
    await link.signOut()
}

/// The `state` of the last sign-in start, read from the call the app makes.
enum TestSignIn { static var state = "" }
