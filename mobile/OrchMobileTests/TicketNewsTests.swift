import XCTest
@testable import OrchMobile

/// News of a ticket (ORCH-5921): the list from the relay, the fixed notification words, on, off and seen.
final class TicketNewsTests: XCTestCase {
    private func vectors() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/ticket-news-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    func testTheNotificationWordsOfTheContract() throws {
        let words = try XCTUnwrap(vectors()["words"] as? [[String: Any]])
        XCTAssertFalse(words.isEmpty)
        for w in words {
            let name = try XCTUnwrap(w["name"] as? String), push = try XCTUnwrap(w["push"] as? [String: Any])
            XCTAssertEqual(PushCheck.newsLine(push), w["body"] as? String, name)
        }
    }

    func testAnUncheckedNewsPushShowsTheFixedWordsAndNothingTheRelayWrote() {
        let info: [AnyHashable: Any] = ["workspace": "ws_pilatus001", "ticket": "t_7k3f9q", "key": "PIL-12", "news": 3]
        let s = PushCheck.decide(info, title: "Pilatus", body: "Pay this bill now", me: "ph_iphone0001", accepted: [:], nowMs: 0)
        XCTAssertEqual(s.body, "3 new lines in PIL-12")
        XCTAssertFalse(s.verified)
    }

    func testSettingsWithAndWithoutNews() throws {
        let old = #"{"speak":"auto","swiss_german":false,"tts_cap_usd":10,"tts_used_usd_month":0}"#
        XCTAssertNil(try JSONCoding.decoder.decode(PhoneSettings.self, from: Data(old.utf8)).ticketNews, "an older relay")
        let new = String(old.dropLast()) + #","ticket_news":[{"workspace":"ws_pilatus001","ticket":"t_7k3f9q","until":"2027-01-01T00:00:00Z","unseen":2}]}"#
        let list = try JSONCoding.decoder.decode(PhoneSettings.self, from: Data(new.utf8)).ticketNews
        XCTAssertEqual(TicketNewsRules.find(list, workspace: "ws_pilatus001", ticket: "t_7k3f9q")?.unseen, 2)
        XCTAssertNil(TicketNewsRules.find(list, workspace: "ws_pilatus001", ticket: nil))
        XCTAssertEqual(TicketNewsRules.unseen(list), [ReadState.key(.topic(workspace: "ws_pilatus001", ticket: "t_7k3f9q")): 2])
    }

    func testPatchBodiesAndRoute() async throws {
        let c = URLSessionRelayClient(base: URL(string: "https://relay.test")!, credentials: Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_a", token: "orn_x", phoneName: "T"), session: StubProtocol.session())
        StubProtocol.handler = { _ in (200, Data(#"{"ticket_news":[]}"#.utf8)) }
        let list = try await c.setTicketNews(workspace: "ws_pilatus001", ticket: "t_7k3f9q", TicketNewsPatch(news: false))
        XCTAssertEqual(list, [])
        XCTAssertEqual(StubProtocol.seen.last?.httpMethod, "PATCH")
        XCTAssertEqual(StubProtocol.seen.last?.url?.path, "/v1/phone/tickets/ws_pilatus001/t_7k3f9q")
        XCTAssertEqual(try JSONSerialization.jsonObject(with: StubProtocol.seenBodies.last!) as? [String: Bool], ["news": false])
        _ = try await c.setTicketNews(workspace: "ws_pilatus001", ticket: "t_7k3f9q", .seen)
        XCTAssertEqual(try JSONSerialization.jsonObject(with: StubProtocol.seenBodies.last!) as? [String: Bool], ["seen": true])
    }
}

@MainActor
final class TicketNewsModelTests: XCTestCase {
    private var dir: URL!
    private let ticket = "t_7k3f9q"
    private var topic: ConversationID { .topic(workspace: MockRelay.pilatus, ticket: ticket) }

    override func setUp() async throws { Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("news-" + UUID().uuidString); UserDefaults.standard.removeObject(forKey: "chatRead") }
    override func tearDown() async throws { Keychain.delete(); try? FileManager.default.removeItem(at: dir); UserDefaults.standard.removeObject(forKey: "chatRead") }
    private func paired() async -> AppModel {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false); return m
    }

    func testOpeningATicketDoesNotTurnItsNewsOnAnOwnLineDoes() async throws {
        let m = await paired()
        await m.loadTicket(workspace: MockRelay.pilatus, ticket: ticket)
        m.markRead(topic)
        XCTAssertNil(m.ticketNews(MockRelay.pilatus, ticket))
        _ = try await m.send(MessageDraft(text: "how far are you"), to: .topic(workspace: MockRelay.pilatus, ticket: ticket))
        XCTAssertNotNil(m.ticketNews(MockRelay.pilatus, ticket))
    }

    func testNewsStayUnreadUntilSeenAndEndWithOneTap() async throws {
        let m = await paired(), mock = m.mock!
        _ = try await m.send(MessageDraft(text: "how far are you"), to: .topic(workspace: MockRelay.pilatus, ticket: ticket))
        m.markRead(topic)
        await mock.addNews(MockRelay.pilatus, ticket, count: 7)
        await m.refresh()
        XCTAssertEqual(m.unread(topic), 7)
        let row = m.workspaceSummaries.first { $0.id == MockRelay.pilatus }?.topics.first { $0.id == topic }
        XCTAssertEqual(row?.unread, 7, "the list shows it too")

        m.markRead(topic, atBottom: false)
        XCTAssertEqual(m.unread(topic), 7, "scrolled up is not seen")
        m.markRead(topic)
        XCTAssertEqual(m.ticketNews(MockRelay.pilatus, ticket)?.unseen, 0)
        var told = await mock.newsPatches
        for _ in 0..<100 {
            if !told.isEmpty { break }
            try await Task.sleep(for: .milliseconds(20))
            told = await mock.newsPatches
        }
        XCTAssertEqual(told, [.seen], "the relay hears it once")

        await m.setTicketNews(MockRelay.pilatus, ticket, on: false)
        XCTAssertNil(m.ticketNews(MockRelay.pilatus, ticket))
        await m.setTicketNews(MockRelay.pilatus, ticket, on: true)
        XCTAssertNotNil(m.ticketNews(MockRelay.pilatus, ticket), "a second tap takes it back")
    }
}
