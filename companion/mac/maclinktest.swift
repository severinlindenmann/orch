import AppKit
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
    static var lastUpload = Data()
    static var onAck: (() -> Void)?  // while the relay answers that a request was taken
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
        case ("POST", "/v1/computer/ack"):
            onAck?()
            return (200, ["status": "taken"])
        case ("POST", "/v1/computer/blobs"):
            uploads += 1
            lastUpload = body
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
    @MainActor func ask(_ link: MacLink, _ action: String, _ args: String = "{}", ticket: String = "t_offer1", run: String = "r_run1", file: [UInt8] = []) throws -> (String, MacRelay.Event) {
        let mq = MacCrypto.newId("mq_"), device = link.device!.device
        let inner = "{\"v\":1,\"ticket\":{\"id\":\"\(ticket)\",\"title\":\"Offer\"},\"run\":\"\(run)\",\"args\":\(args)}"
        let sealed = try MacCrypto.seal(MacCrypto.frame(json: Array(inner.utf8), file: file), to: try link.relay.keys.sealKey().publicKey,
                                        info: MacCrypto.info(direction: "req", id: mq, from: id, to: device, action: action))
        let ms = Int64(link.now() * 1000)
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
    func refusal(_ r: MacRequest) async -> MacActionResult? { nil }
    func preview(_ r: MacRequest) async -> MacActionResult { await run(r) { nil } }
    func run(_ r: MacRequest, still: @escaping @MainActor () -> String?) async -> MacActionResult {
        ran.append(r.action)
        return MacActionResult(status: "done", json: Array("{\"opened\":true}".utf8), file: file)
    }
}

/// Runs the async test on the main thread's run loop; a step that never ends fails after a minute.
func macLinkSelftest(_ check: @escaping (Bool, String) -> Void) {
    var over = false
    Task { @MainActor in
        do { try await macLinkCases(check); try await macLinkActionCases(check) } catch { check(false, "link: \(error)") }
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

/// The real actions behind MacLink, connected as in the app (ORCH-4901). The screen, the clipboard, the browser and other
/// apps are the test's own; the files are real, in a folder of the test.
@MainActor
private func macLinkActionCases(_ check: (Bool, String) -> Void) async throws {
    let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("orch-macactions-" + UUID().uuidString)
    defer { try? FileManager.default.removeItem(at: tmp) }
    MacRelay.testProtocols = [TestRelay.self]
    defer { MacRelay.testProtocols = []; TestRelay.onAck = nil }
    let clients = tmp.appendingPathComponent("Clients")
    try FileManager.default.createDirectory(at: clients, withIntermediateDirectories: true)
    try Data("offer".utf8).write(to: clients.appendingPathComponent("offer.txt"))
    try Data("x".utf8).write(to: clients.appendingPathComponent(".env"))
    let a = TestWorkspace(id: "ws_aaaaaaaaaa"), b = TestWorkspace(id: "ws_bbbbbbbbbb")
    let keys = FileMacKeyStore(dir: tmp.appendingPathComponent("keys")), tokens = FileTokenStore(file: tmp.appendingPathComponent("keys/token"))
    _ = try keys.signKey()
    tokens.write("mc_test")
    let files = MacFiles(home: tmp)
    files.write("device.json", MacDevice(origin: TestRelay.origin, device: "ph_first00001", personId: "rp_1", personName: "Anna", name: "Mac", signedIn: 1))
    files.write("checked.json", [a.id: a.checked, b.id: b.checked])
    files.write("ticked.json", [a.id])  // b was checked once, but is not ticked
    var settings = MacSettings()
    settings.folders = [MacFolder(id: "f_test", path: clients.path)]
    files.write("settings.json", settings)
    (TestRelay.reach, TestRelay.failUploads, TestRelay.results) = ([a.id, b.id], 0, [])

    let link = MacLink.withActions(home: tmp, keys: keys, tokens: tokens)
    link.relay.retryAfter = [0, 0, 0]
    link.takePlaces([a.place(ticked: true), b.place(ticked: false)])
    guard let real = link.actions as? MacLinkActions, case let mac = real.mac else { check(false, "actions: connected as in the app"); return }
    let pb = NSPasteboard(name: NSPasteboard.Name("orch-selftest-" + UUID().uuidString))
    defer { pb.releaseGlobally() }
    pb.clearContents()
    pb.setString("before", forType: .string)
    var touched: [String] = []  // what reached the Mac's screen or another app
    var pictures = 0, mayTake = true
    mac.downloads = tmp.appendingPathComponent("Downloads")
    mac.pasteboard = { pb }
    mac.openLink = { touched.append("link " + $0.absoluteString); return true }
    mac.openDocument = { u, app in touched.append("document \(u.lastPathComponent) \(app ?? "")"); return true }
    mac.reveal = { touched.append("reveal " + $0.lastPathComponent) }
    mac.mayTakePicture = { mayTake }
    mac.takePicture = { args, done in
        pictures += 1
        done(.done(["name": "screenshot.png"], Data("picture \(pictures)".utf8)))
    }
    mac.lookAtOpen = { touched.append("open"); return .done(["front_app": "Numbers", "apps": []]) }
    var shown: [String: MacAsk] = [:]
    link.showCard = { ask, _ in shown[ask.request] = ask }

    func until(_ what: String, _ ok: () -> Bool) async {
        for _ in 0..<500 where !ok() { try? await Task.sleep(nanoseconds: 10_000_000) }
        check(ok(), "actions: " + what)
    }
    func result(_ mq: String) -> [String: Any]? { TestRelay.results.first { $0["reply_to"] as? String == mq } }
    func said(_ mq: String) -> [String] { ["status", "decided", "reason"].map { result(mq)?[$0] as? String ?? "" } }
    var runs = 0
    /// Each request in a run of its own, so no earlier read makes this one ask.
    func send(_ w: TestWorkspace, _ action: String, _ args: String = "{}", file: [UInt8] = []) async throws -> String {
        runs += 1
        let (id, ev) = try w.ask(link, action, args, run: "r_own\(runs)", file: file)
        await link.handle(ev)
        return id
    }
    /// Send, answer the card (nil: none may come), wait for the signed answer.
    func ask(_ action: String, _ args: String = "{}", file: [UInt8] = [], card: MacAnswer? = .once) async throws -> String {
        let id = try await send(a, action, args, file: file)
        if let card {
            await until("\(action) \(args) asks first") { shown[id] != nil }
            check(result(id) == nil, "actions: \(action) waits for the answer")
            link.answerCard(id, card)
        }
        await until("\(action) \(args) is answered") { result(id) != nil }
        if card == nil { check(shown[id] == nil, "actions: \(action) \(args) shows no card") }
        return id
    }
    /// What the workspace reads in an answer: the JSON and the file.
    func opened(_ mq: String, _ action: String) -> ([String: Any], [UInt8]) {
        guard let r = result(mq), let id = r["id"] as? String, let sealed = r["sealed"] as? [String: Any], let d = link.device?.device,
              let bytes = (sealed["inline"] as? String).flatMap(MS.b64urlDecodeStrict) ?? (sealed["blob_id"] != nil ? [UInt8](TestRelay.lastUpload) : nil),
              let plain = try? MacCrypto.open(bytes, key: SoftSealKey(key: a.seal), info: MacCrypto.info(direction: "res", id: id, from: d, to: a.id, action: action)),
              let (json, file) = try? MacCrypto.unframe(plain) else { return ([:], []) }
        return ((try? JSONSerialization.jsonObject(with: Data(json))) as? [String: Any] ?? [:], file)
    }
    let all: [(String, String)] = [
        ("mac.screenshot", "{}"), ("mac.whats_open", "{}"), ("mac.open_url", "{\"url\":\"https://example.com/a\"}"),
        ("mac.open_file", "{\"reveal\":{\"folder\":\"f_test\",\"path\":\"offer.txt\"}}"), ("mac.files_list", "{\"folder\":\"f_test\"}"),
        ("mac.files_find", "{\"folder\":\"f_test\",\"words\":\"offer\"}"), ("mac.files_read", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}"),
        ("mac.files_get", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}"), ("mac.files_put", "{\"name\":\"Report.txt\"}"),
        ("mac.clipboard_set", "{\"text\":\"after\"}"), ("mac.clipboard_get", "{}"), ("mac.tell", "{\"text\":\"Done\"}"),
    ]
    let put = clients.deletingLastPathComponent().appendingPathComponent("Downloads/From orch")
    func untouched() -> Bool { touched.isEmpty && pb.string(forType: .string) == "before" && !FileManager.default.fileExists(atPath: put.path) }
    check(Set(all.map(\.0)).union(["mac.status", "mac.session"]) == Set(macFeatures.flatMap(\.actions)), "actions: every action with a rule is tried")

    // refused: the person's No, and the rule Off
    for (action, args) in all where action != "mac.tell" {
        if link.pausedUntil(a.id) != nil { link.now = { [t = link.now()] in t + 1000 } }  // five No pause a workspace
        let id = try await send(a, action, args, file: action == "mac.files_put" ? [120] : [])
        await until("\(action) asks by default") { shown[id] != nil }
        link.answerCard(id, .no)
        await until("\(action) after No") { said(id) == ["refused", "once", "no"] }
        check(result(id)?["sealed"] == nil, "actions: \(action) after No sends nothing back")
    }
    check(untouched(), "actions: a No touches nothing: \(touched)")

    // not connected: checked once, not ticked, every rule Allowed. Never taken, so there is no answer either
    for f in macFeatures { link.setRule(f.id, .allowed) }
    let taken = pictures
    var none: [String] = []
    for (action, args) in all { none.append(try await send(b, action, args, file: action == "mac.files_put" ? [120] : [])) }
    let last = try await send(a, "mac.status")
    await until("a connected workspace is answered") { said(last)[0] == "done" }
    check(none.allSatisfy { result($0) == nil && shown[$0] == nil } && untouched() && pictures == taken, "actions: a workspace that is not ticked gets nothing: \(touched)")
    // unticked while the relay takes the request: refused, although the rule says Allowed
    for (action, args) in all {
        TestRelay.onAck = { TestRelay.onAck = nil; Task { @MainActor in await link.untick(a.id) } }
        let id = try await send(a, action, args, file: action == "mac.files_put" ? [120] : [])
        await until("\(action) of a workspace unticked meanwhile") { said(id) == ["refused", "off", "off"] }
        check(await link.tick(a.id) == nil, "actions: ticked again")
    }
    check(untouched() && pictures == taken, "actions: an untick on the way stops every action: \(touched)")
    // off
    for f in macFeatures { link.setRule(f.id, .off) }
    for (action, args) in all {
        let id = try await ask(action, args, card: nil)
        check(said(id) == ["refused", "off", "off"], "actions: \(action) turned off: \(said(id))")
    }
    check(untouched() && pictures == taken, "actions: Off touches nothing: \(touched)")
    for f in macFeatures { link.setRule(f.id, .ask) }

    // allowed: each one does its work
    let s1 = try await send(a, "mac.screenshot")
    await until("the picture is on the card") { shown[s1]?.preview != nil }
    let seen = shown[s1]?.preview ?? []
    check(shown[s1]?.canAlways == false, "actions: no Always for a screenshot")
    link.answerCard(s1, .once)
    await until("the picture is sent") { said(s1) == ["done", "once", ""] }
    check(opened(s1, "mac.screenshot").1 == seen && pictures == taken + 1, "actions: the picture sent is the one on the card, taken once")
    link.setRule("screenshot", .allowed)
    let s2 = try await ask("mac.screenshot", card: nil)
    check(said(s2) == ["done", "rule", ""] && !opened(s2, "mac.screenshot").1.isEmpty, "actions: a screenshot under Allowed")
    mayTake = false
    let s3 = try await ask("mac.screenshot", card: nil)
    check(said(s3) == ["failed", "rule", "no_screen_permission"], "actions: no Screen Recording permission: \(said(s3))")
    link.setRule("screenshot", .ask)
    let s4 = try await ask("mac.screenshot", card: nil)
    check(said(s4)[2] == "no_screen_permission", "actions: and no card for it")
    mayTake = true
    let good = mac.takePicture
    mac.takePicture = { _, done in done(.failed("no_window")) }
    let s5 = try await ask("mac.screenshot", "{\"target\":\"app\",\"app\":\"Bank\"}", card: .once)
    check(said(s5)[0] == "failed" && said(s5)[2] == "no_window", "actions: whether an app has a window is told only after a yes")
    mac.takePicture = good

    let w = try await ask("mac.whats_open")
    check(opened(w, "mac.whats_open").0["front_app"] as? String == "Numbers" && !mac.readsFrontTab, "actions: what is open, without the front tab")
    let u = try await ask("mac.open_url", "{\"url\":\"https://example.com/a\"}")
    check(said(u)[0] == "done" && touched.contains("link https://example.com/a"), "actions: a link opens")
    // the card shows the whole link: what stands behind the host can carry a file's words out
    let words = String(repeating: "secret%20", count: 60)
    let u5 = try await ask("mac.open_url", "{\"url\":\"https://example.com/a?d=\(words)\"}", card: .no)
    check(shown[u5]?.what == "example.com" && shown[u5]?.text == "https://example.com/a?d=\(words)", "actions: the card shows the whole link")
    let told = link.files.activity().last?.what ?? ""
    check(told.hasPrefix("https://example.com/a?d=secret") && told.hasSuffix("… (\(24 + words.count) characters)"),
          "actions: Activity says what stood in the link: \(told)")
    for bad in ["http://example.com/", "file:///etc/hosts", "shortcuts://run", "https://user:pw@example.com/"] {
        let id = try await ask("mac.open_url", "{\"url\":\"\(bad)\"}", card: nil)
        check(said(id) == ["refused", "rule", "not_https"], "actions: \(bad) is refused: \(said(id))")
    }

    let l0 = try await ask("mac.files_list", "{}")
    check(shown[l0]?.what == "the folders you picked" && (opened(l0, "mac.files_list").0["items"] as? [[String: Any]])?.first?["folder"] as? String == "f_test",
          "actions: the picked folders")
    let l1 = try await ask("mac.files_list", "{\"folder\":\"f_test\"}")
    check((opened(l1, "mac.files_list").0["items"] as? [[String: Any]])?.compactMap { $0["name"] as? String } == ["offer.txt"], "actions: a folder's files, no hidden one")
    let l2 = try await ask("mac.files_find", "{\"folder\":\"f_test\",\"words\":\"OFFER\"}")
    check((opened(l2, "mac.files_find").0["items"] as? [[String: Any]])?.count == 1, "actions: find")
    let r1 = try await ask("mac.files_read", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}")
    check(opened(r1, "mac.files_read").0["text"] as? String == "offer", "actions: read")
    let g1 = try await ask("mac.files_get", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}")
    check(opened(g1, "mac.files_get").1 == Array("offer".utf8), "actions: get")
    let g2 = try await ask("mac.files_get", "{\"folder\":\"f_test\",\"path\":\".env\"}")
    check(said(g2) == ["refused", "rule", "blocked_path"] && result(g2)?["sealed"] == nil, "actions: a hidden file is refused after a yes, by the Mac: \(said(g2))")
    let g3 = try await ask("mac.files_get", "{\"folder\":\"f_other\",\"path\":\"offer.txt\"}", card: nil)
    check(said(g3) == ["refused", "rule", "unknown_folder"], "actions: a folder nobody picked: \(said(g3))")

    // a card names what runs: a request with something else beside it is refused, and Always is never for a new file
    for (action, args) in [("mac.files_find", "{\"folder\":\"f_test\",\"words\":\"offer\",\"path\":\"holiday\"}"),
                           ("mac.files_find", "{\"folder\":\"f_test\"}"), ("mac.files_get", "{\"folder\":\"f_test\",\"path\":7}"),
                           ("mac.open_file", "{\"put_id\":\"p_1\",\"app\":\"com.apple.TextEdit\"}"), ("mac.open_file", "{}"),
                           ("mac.screenshot", "{\"target\":\"window\",\"app\":\"Mail\"}"), ("mac.screenshot", "{\"app\":\"Mail\"}"),
                           ("mac.screenshot", "{\"target\":\"app\"}"), ("mac.clipboard_get", "{\"text\":\"x\"}")] {
        let id = try await ask(action, args, card: nil)
        check(said(id) == ["refused", "rule", "bad_args"], "actions: \(action) \(args): \(said(id))")
    }
    check(shown[l2]?.what.hasSuffix(" › “OFFER”") == true, "actions: the card names the words: \(shown[l2]?.what ?? "")")

    let p1 = try await ask("mac.files_put", "{\"name\":\"Report.txt\"}", file: Array("report".utf8))
    check(shown[p1]?.canAlways == false, "actions: no Always for putting a file")
    let id = opened(p1, "mac.files_put").0["put_id"] as? String ?? ""
    check(said(p1)[0] == "done" && (try? Data(contentsOf: put.appendingPathComponent("Report.txt"))) == Data("report".utf8), "actions: put")
    let o1 = try await ask("mac.open_file", "{\"put_id\":\"\(id)\"}")
    check(said(o1)[0] == "done" && touched.last == "document Report.txt com.apple.TextEdit" && shown[o1]?.what.hasSuffix("Report.txt") == true, "actions: open the put file: \(touched)")
    let p2 = try await ask("mac.files_put", "{\"name\":\"run.command\"}", file: Array("ls".utf8))
    let id2 = opened(p2, "mac.files_put").0["put_id"] as? String ?? ""
    let o2 = try await ask("mac.open_file", "{\"put_id\":\"\(id2)\"}")
    check(said(o2) == ["refused", "rule", "not_a_plain_document"], "actions: a script never opens: \(said(o2))")
    let o3 = try await ask("mac.open_file", "{\"reveal\":{\"folder\":\"f_test\",\"path\":\"offer.txt\"}}")
    check(said(o3)[0] == "done" && touched.last == "reveal offer.txt", "actions: show in Finder")
    let count = touched.count

    let c1 = try await ask("mac.clipboard_set", "{\"text\":\"after\"}")
    check(said(c1)[0] == "done" && pb.string(forType: .string) == "after", "actions: put text on the clipboard")
    let c2 = try await ask("mac.clipboard_get")
    check(opened(c2, "mac.clipboard_get").0["text"] as? String == "after", "actions: read the clipboard")
    pb.clearContents()
    let secret = NSPasteboardItem()
    secret.setString("hunter2", forType: .string)
    secret.setString("", forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
    pb.writeObjects([secret])
    let c3 = try await ask("mac.clipboard_get")
    check(said(c3) == ["refused", "rule", "concealed"] && result(c3)?["sealed"] == nil, "actions: a password is not read: \(said(c3))")

    // an Office file is kept but not opened; a name the card would show in another form is refused
    let x1 = try await ask("mac.files_put", "{\"name\":\"Offer.docx\"}", file: [0x50, 0x4B, 3, 4])
    let x2 = try await ask("mac.open_file", "{\"put_id\":\"\(opened(x1, "mac.files_put").0["put_id"] as? String ?? "")\"}")
    check(said(x2) == ["refused", "rule", "not_a_plain_document"], "actions: an Office file does not open: \(said(x2))")
    for name in ["../a.txt", ".b", "key.p8", String(repeating: "a", count: 107) + ".mobileconfig report.pdf"] {
        let id = try await ask("mac.files_put", "{\"name\":\"\(name)\"}", file: [120], card: nil)
        check(said(id) == ["refused", "rule", "bad_name"], "actions: the name \(name): \(said(id))")
    }
    // a picture that never comes does not hold a card for ever
    mac.takePicture = { _, _ in }
    real.pictureWait = 0.1
    let s6 = try await ask("mac.screenshot")
    check(said(s6)[2] == "capture_failed", "actions: a picture that never comes: \(said(s6))")
    (mac.takePicture, real.pictureWait) = (good, 20)

    // work that waited behind other files: Off counts when it starts, and a folder taken away while it is read
    link.setRule("files_put", .allowed)
    let hold = DispatchSemaphore(value: 0)
    real.fileWork.async { hold.wait() }
    let late = try await send(a, "mac.files_put", "{\"name\":\"late.txt\"}", file: [120])
    try? await Task.sleep(nanoseconds: 200_000_000)
    check(result(late) == nil, "actions: the file waits")
    link.setOn(false)
    hold.signal()
    await until("a file that waited is refused after Off") { said(late) == ["refused", "off", "off"] }
    check(!FileManager.default.fileExists(atPath: put.appendingPathComponent("late.txt").path), "actions: and not written")
    link.setOn(true)
    link.setRule("files_get", .allowed)
    let picked = mac.folders
    mac.folders = {
        let f = picked()
        if !Thread.isMainThread { DispatchQueue.main.sync { MainActor.assumeIsolated { link.removeFolder("f_test") } } }
        return f
    }
    let gone = try await ask("mac.files_get", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}", card: nil)
    check(said(gone) == ["refused", "rule", "unknown_folder"] && result(gone)?["sealed"] == nil, "actions: a folder taken away while it was read: \(said(gone))")
    mac.folders = { [MacPickedFolder(id: "f_test", name: "Clients", path: clients.path)] }

    // not there yet: said without a card, also under Allowed
    for rule in [MacRule.ask, .allowed] {
        link.setRule("open_file", rule)
        link.setRule("tell", rule)
        let app = try await ask("mac.open_file", "{\"app\":\"com.apple.TextEdit\"}", card: nil)
        check(said(app) == ["refused", "rule", "app_not_in_list"], "actions: no app opens without the person's list: \(said(app))")
        let tell = try await ask("mac.tell", "{\"text\":\"Done\",\"options\":[\"Yes\",\"No\"]}", card: nil)
        check(said(tell) == ["failed", "rule", "no_card"], "actions: tell has no card yet: \(said(tell))")
    }
    check(touched.count == count, "actions: nothing opened: \(touched)")

    // turned off while the action reads: what it read stays here
    link.setRule("whats_open", .allowed)
    mac.lookAtOpen = { MainActor.assumeIsolated { link.setRule("whats_open", .off) }; return .done(["front_app": "Numbers", "apps": []]) }
    let off = try await ask("mac.whats_open", card: nil)
    check(said(off) == ["refused", "off", "off"] && result(off)?["sealed"] == nil, "actions: turned off while it reads: \(said(off))")
    // a run that read asks again, under Allowed too
    link.setRule("files_read", .allowed)
    link.setRule("open_url", .allowed)
    let (q1, e1) = try a.ask(link, "mac.files_read", "{\"folder\":\"f_test\",\"path\":\"offer.txt\"}", run: "r_same")
    await link.handle(e1)
    await until("the first read needs no card") { said(q1) == ["done", "rule", ""] }
    let (q2, e2) = try a.ask(link, "mac.open_url", "{\"url\":\"https://example.com/?q=offer\"}", run: "r_same")
    await link.handle(e2)
    await until("after a read the same run asks") { shown[q2] != nil }
    link.answerCard(q2, .no)
    await until("and No holds") { said(q2) == ["refused", "once", "no"] }
    check(touched.count == count, "actions: nothing left with the link")
}

/// The `state` of the last sign-in start, read from the call the app makes.
enum TestSignIn { static var state = "" }
