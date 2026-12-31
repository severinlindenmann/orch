import XCTest
@testable import OrchMobile

/// A relay with 1,000 messages of which three are of ticket `t_old0001`, the oldest ones. It knows the ticket filter or,
/// like an older one, ignores it. Pages are made on the URL loading thread.
private final class TicketRelay: @unchecked Sendable {
    private struct Page: Encodable { let items: [PhoneMessage]; let next: String?; let ticket: String? }
    var all: [PhoneMessage] = [], filters = true
    private(set) var plain = 0, filtered = 0
    func page(_ r: URLRequest) -> Data {
        var q: [String: String] = [:]
        for i in URLComponents(url: r.url!, resolvingAgainstBaseURL: false)?.queryItems ?? [] { q[i.name] = i.value }
        let ticket = filters ? q["ticket"] : nil
        if ticket == nil { plain += 1 } else { filtered += 1 }
        let view = ticket.map { t in all.filter { $0.message.ticket == t && $0.workspaceId == q["workspace"] } } ?? all
        let start = q["after"].flatMap { a in view.firstIndex { $0.id == a } }.map { $0 + 1 } ?? 0
        let end = min(start + 100, view.count)
        return try! JSONCoding.encoder.encode(Page(items: Array(view[start..<end]), next: end < view.count ? view[end - 1].id : nil, ticket: ticket))
    }
}

/// ORCH-6290: an old ticket with no message on the phone loads only its own messages.
@MainActor
final class TicketPagesTests: XCTestCase {
    private let ws = "ws_a", me = "ph_1"
    private let start = SharedISO.iso.date(from: "2026-11-20T12:00:00Z")!
    private var dirs: [URL] = [], suites: [String] = []
    private var old: ConversationID { .topic(workspace: ws, ticket: "t_old0001") }

    override func tearDown() async throws {
        StubProtocol.handler = nil; Keychain.delete()
        for d in dirs { try? FileManager.default.removeItem(at: d) }
        for s in suites { UserDefaults(suiteName: s)?.removePersistentDomain(forName: s) }
        for k in ["mockBig", "mockLatencyMs", AppModel.signedOnlyKey] { UserDefaults.standard.removeObject(forKey: k) }
        dirs = []; suites = []
    }

    /// Newest first: message `n` of `count` is `n` minutes after the start; the first three are the old ticket's.
    private func messages(_ count: Int) -> [PhoneMessage] {
        (0..<count).reversed().map { n in
            PhoneMessage(message: TextMessage(id: "m\(n)", from: ws, to: me, type: "text", createdAt: SharedISO.iso.string(from: start.addingTimeInterval(Double(n) * 60)),
                                              ticket: n < 3 ? "t_old0001" : "t_new0001", body: TextBody(text: "x")), workspaceName: "A")
        }
    }
    private func model(_ relay: TicketRelay) throws -> AppModel {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("tp-\(UUID().uuidString)"), name = "tp-\(UUID().uuidString)"
        dirs.append(dir); suites.append(name)
        let defaults = UserDefaults(suiteName: name)!
        defaults.set(true, forKey: AppModel.installedMarkerKey); defaults.set(false, forKey: AppModel.signedOnlyKey)
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: me, token: "orn_tp", phoneName: "T"))
        StubProtocol.handler = { r in
            r.url?.path == "/v1/phone/messages" ? (200, relay.page(r)) : (200, Data(#"{"items":[]}"#.utf8))
        }
        return AppModel(useMock: false, session: StubProtocol.session(), voiceMode: .scripted, outboxDirectory: dir,
                        speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false, defaults: defaults)
    }
    private func ofOld(_ m: AppModel) -> Int { m.messages.filter { $0.message.ticket == "t_old0001" }.count }

    func testAnOldTicketLoadsOnlyItsOwnMessages() async throws {
        let relay = TicketRelay(); relay.all = messages(1_000)
        let m = try model(relay)
        await m.reloadMessages()
        let cursor = m.messagesNext
        XCTAssertEqual(ofOld(m), 0); XCTAssertTrue(m.hasOlderMessages(in: old))
        await m.loadOlderMessages(in: old)
        XCTAssertEqual(ofOld(m), 3); XCTAssertEqual(m.messages.count, 103, "nothing of another ticket came with it")
        XCTAssertEqual(relay.filtered, 1); XCTAssertEqual(relay.plain, 1)
        XCTAssertFalse(m.hasOlderMessages(in: old), "read to its beginning")
        XCTAssertEqual(m.messagesNext, cursor, "the list of all messages is where it was")
        XCTAssertTrue(m.hasOlderMessages, "General still has earlier ones")
        await m.reloadMessages()
        XCTAssertEqual(m.messagesNext, cursor, "a normal look does not move it either")
        XCTAssertNil(m.messagesWholeTo)
    }

    /// The ticket's old messages say nothing about how far the list of all messages is whole: after a long time away the
    /// hole is still closed down to what the list had.
    func testATicketsOwnPageDoesNotCloseTheHole() async throws {
        let relay = TicketRelay(); relay.all = messages(150)
        let m = try model(relay)
        await m.reloadMessages()                                  // the newest 100: m149…m50
        await m.loadOlderMessages(in: old)                        // and the ticket's m2…m0
        relay.all = messages(2_000)
        await m.reloadMessages()
        XCTAssertNotNil(m.messagesWholeTo, "far away: not all read yet")
        XCTAssertTrue(m.hasOlderMessages(in: old), "the ticket is asked again")
        while m.messagesWholeTo != nil { await m.loadOlderMessages() }
        XCTAssertGreaterThanOrEqual(m.messages.count, 1_950)
    }

    func testAnOlderRelayPagesThroughAllMessagesAsBefore() async throws {
        let relay = TicketRelay(); relay.all = messages(250); relay.filters = false
        let m = try model(relay)
        await m.reloadMessages()
        await m.loadOlderMessages(in: old)
        XCTAssertEqual(ofOld(m), 0)
        while m.hasOlderMessages(in: old) { await m.loadOlderMessages(in: old) }
        XCTAssertEqual(ofOld(m), 3); XCTAssertEqual(m.messages.count, 250); XCTAssertEqual(relay.filtered, 0)
    }

    /// The times for the ticket: the walk's phone after months (`MockBig`, 5,000 messages), 150 ms for each answer of
    /// the relay. Before = what the app did until now (pages of all messages), after = the ticket's own pages; both until
    /// the ticket's messages are whole. Reported, never asserted.
    func testTimesOfOpeningAnOldTicket() async throws {
        UserDefaults.standard.set(true, forKey: "mockBig"); UserDefaults.standard.set(150, forKey: "mockLatencyMs")
        UserDefaults.standard.set(false, forKey: AppModel.signedOnlyKey)
        let id = ConversationID.topic(workspace: "ws_sales00001", ticket: MockBig.oldTicket)
        var counts: [Int] = []
        for own in [false, true] {
            Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_tp", phoneName: "T"))
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("tp-\(UUID().uuidString)")
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true); dirs.append(dir)
            let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
            await m.refresh()
            let ofTicket = { m.messages.filter { $0.message.ticket == MockBig.oldTicket && $0.workspaceId == "ws_sales00001" }.count }
            XCTAssertEqual(ofTicket(), 0, "the phone holds nothing of it yet")
            let had = m.messages.count
            var pages = 0
            let began = ContinuousClock.now
            if own {
                while m.hasOlderMessages(in: id) && pages < 100 { await m.loadOlderMessages(in: id); pages += 1 }
            } else {
                while m.hasOlderMessages && pages < 100 { await m.loadOlderMessages(); pages += 1 }
            }
            let took = (ContinuousClock.now - began).components
            counts.append(ofTicket())
            print("WALK old_ticket_\(own ? "after" : "before") ms \(took.seconds * 1000 + took.attoseconds / 1_000_000_000_000_000) pages \(pages) messages_loaded \(m.messages.count - had)")
        }
        XCTAssertGreaterThan(counts[1], 0); XCTAssertEqual(counts[0], counts[1], "the same messages either way")
    }
}
