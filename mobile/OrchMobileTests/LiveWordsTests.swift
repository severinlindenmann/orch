import XCTest
@testable import OrchMobile

/// ORCH-7021: the helper's words while it writes its answer, and when this phone had a push.
@MainActor final class LiveWordsTests: XCTestCase {
    private func item(_ id: String, _ side: ConvItem.Side, replyTo: String? = nil) -> ConvItem {
        var i = ConvItem(id: id, at: "2027-01-02T10:00:00Z", side: side, text: id); i.replyTo = replyTo; return i
    }
    private func words(_ text: String, n: Int = 1) -> LiveWords { LiveWords(workspace: "ws_a", replyTo: "m_1", text: text, n: n, at: "2027-01-02T10:00:05Z") }

    func testTheStreamCarriesWords() {
        var p = FeedEvents(), got: [PhoneItem] = []
        for l in ["event: words", #"data: {"workspace":"ws_a","reply_to":"m_1","text":"Two","message":{"id":"m_9"}}"#, "",
                  "event: words", "data: nonsense", "", "event: words", #"data: {"text":"no message"}"#, ""] { if let i = p.line(l) { got.append(i) } }
        XCTAssertEqual(got.count, 1)
        XCTAssertEqual(got.first?.isWords, true)
        XCTAssertEqual(got.first?.message["id"]?.string, "m_9")
        XCTAssertNil(got.first?.cursor, "the place in the feed stays")
    }

    func testWordsThatComeAgainLaterAreDropped() {
        var all: [String: LiveWords] = [:]
        let now = Date(timeIntervalSince1970: 1_000)
        LiveWords.take(words("Two are open.", n: 2), into: &all, now: now)
        LiveWords.take(words("Two", n: 1), into: &all, now: now)
        XCTAssertEqual(all["ws_a"]?.text, "Two are open.")
    }

    func testTheWordsStandLastUntilTheAnswerIsThere() {
        let older = item("m_0", .them), me = item("m_1", .me), w = words("Two are open.")
        let shown = LiveWords.showing(w, in: [older, me])
        XCTAssertEqual(shown.map(\.text), ["m_0", "m_1", "Two are open."])
        XCTAssertEqual(shown.last?.writing, true)
        XCTAssertEqual(LiveWords.showing(w, in: [older]).count, 2, "the text itself is not drawn yet")
        XCTAssertEqual(LiveWords.showing(w, in: [older, me, item("m_2", .them, replyTo: "m_1")]).count, 3, "its answer")
        XCTAssertEqual(LiveWords.showing(w, in: [older, me, item("m_2", .them)]).count, 3, "an answer that names no text")
        XCTAssertEqual(LiveWords.showing(w, in: [older, me, item("m_2", .me)]).count, 4, "my next text")
        XCTAssertEqual(LiveWords.showing(nil, in: [me]), [me])
    }

    func testTheEndLeavesThemAMomentAndNobodyRenewingTakesThemAway() {
        var all: [String: LiveWords] = [:]
        let now = Date(timeIntervalSince1970: 1_000)
        LiveWords.take(words(""), into: &all, now: now)
        XCTAssertTrue(all.isEmpty)
        LiveWords.take(words("Two"), into: &all, now: now)
        XCTAssertEqual(all["ws_a"]?.until, now.addingTimeInterval(LiveWords.kept))
        LiveWords.take(words("", n: 2), into: &all, now: now)
        XCTAssertEqual(all["ws_a"]?.text, "Two")
        XCTAssertEqual(all["ws_a"]?.until, now.addingTimeInterval(LiveWords.gap))
        LiveWords.take(words("older", n: 2), into: &all, now: now)
        XCTAssertEqual(all["ws_a"]?.text, "Two", "nothing older after the end")
    }

    func testTheModelDropsThemByItself() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.takeWords(words("Two"))
        XCTAssertEqual(m.liveWords["ws_a"]?.text, "Two")
        m.takeWords(words("Two are open.", n: 2), now: Date().addingTimeInterval(-LiveWords.kept))
        for _ in 0..<100 where m.liveWords["ws_a"] != nil { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertNil(m.liveWords["ws_a"])
    }

    func testThePhoneSaysWhenItHadAPushOnce() async throws {
        let asked = Asked()
        StubProtocol.handler = { @Sendable req in
            if req.url?.path == "/v1/phone/push-seen" { asked.add(req.url?.query ?? "") }
            return (200, Data("{}".utf8))
        }
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_livewords1", token: "orn_livewords", phoneName: "Test"))
        addTeardownBlock { @MainActor in Keychain.delete() }
        UserDefaults.standard.set(true, forKey: AppModel.installedMarkerKey)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let m = AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        for _ in 0..<2 { await m.tellDelivered("m_1234567890abcdef", at: Date(timeIntervalSince1970: 1_800_000_000.5)) }
        // the underscore is written as %5F
        XCTAssertEqual(asked.all, ["id=m%5F1234567890abcdef&at=1800000000500"])
    }

    private final class Asked: @unchecked Sendable {
        private let lock = NSLock(); private var got: [String] = []
        func add(_ s: String) { lock.lock(); got.append(s); lock.unlock() }
        var all: [String] { lock.lock(); defer { lock.unlock() }; return got }
    }
}
