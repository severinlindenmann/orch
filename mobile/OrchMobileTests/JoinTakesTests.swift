import XCTest
@testable import OrchMobile

/// ORCH-3546: extra takes of a new topic leave as soon as the relay stored the first message (`join` + `reply_to`), not
/// after the workspace's ack, keep their place right after it, and show inside that topic, never as a second one.
@MainActor
final class JoinTakesTests: XCTestCase {
    var dir: URL!
    override func setUp() async throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("join-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        UserDefaults.standard.removeObject(forKey: "mockFail")
    }
    override func tearDown() async throws { try? FileManager.default.removeItem(at: dir) }

    private func voice(_ name: String, writing: Bool = false) throws -> MessageDraft {
        let f = dir.appendingPathComponent(name)
        try Data(repeating: 1, count: 64).write(to: f)
        return MessageDraft(voice: DraftVoice(url: f, duration: 3, transcript: writing ? "" : "more", lang: "en", langSource: .detected, writing: writing))
    }

    func testATakeLeavesRightAfterItsFirstMessageWithoutWaitingForTheAck() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        await relay.setAutoDeliver(false)   // the computer sleeps: no ack comes
        let first = try ob.enqueue(MessageDraft(text: "Fix the garden fence"), to: .newTopic(workspace: MockRelay.pilatus))
        let take = try ob.enqueue(MessageDraft(text: "and the hinge"), to: .newTopic(workspace: MockRelay.pilatus), joinAfter: first.clientId)
        XCTAssertEqual(Outbox.lane(of: take), Outbox.lane(of: first), "the take keeps its place right after its first message")
        _ = await ob.flush(using: relay)
        let sent = await relay.requests
        XCTAssertEqual(sent.map(\.clientId), [first.clientId, take.clientId])
        let firstId = try XCTUnwrap(ob.item(clientId: first.clientId)?.sentMessageId)
        let wire = try XCTUnwrap(sent.last)
        XCTAssertEqual(wire.join, true); XCTAssertEqual(wire.replyTo, firstId); XCTAssertNil(wire.ticket); XCTAssertNil(wire.humanReview)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(wire)) as? [String: Any])
        XCTAssertEqual(json["join"] as? Bool, true); XCTAssertEqual(json["reply_to"] as? String, firstId)
    }

    func testATakeWaitsWhileItsFirstMessageIsNotStored() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let take = try ob.enqueue(MessageDraft(text: "lonely"), to: .newTopic(workspace: MockRelay.pilatus), joinAfter: "not-stored-yet")
        _ = await ob.flush(using: relay)
        let sent = await relay.requests
        XCTAssertTrue(sent.isEmpty, "never sent as a new topic of its own")
        XCTAssertTrue(try XCTUnwrap(ob.item(clientId: take.clientId)).isWaiting)
    }

    func testTheRelayIdLetsATakeGoAndAKnownTicketWins() throws {
        let ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let take = try ob.enqueue(MessageDraft(text: "more"), to: .newTopic(workspace: MockRelay.pilatus), joinAfter: "first")
        XCTAssertNil(try Outbox.request(for: take).join, "no join before the relay stored the first message")
        XCTAssertTrue(ob.resolveJoins(ticketFor: { _ in nil }, messageFor: { $0 == "first" ? "m_f1rst00000000a01" : nil }))
        let ready = try XCTUnwrap(ob.item(clientId: take.clientId))
        XCTAssertTrue(ready.joinReady)
        let r = try Outbox.request(for: ready)
        XCTAssertEqual(r.join, true); XCTAssertEqual(r.replyTo, "m_f1rst00000000a01"); XCTAssertNoThrow(try r.validate())
        XCTAssertTrue(ob.resolveJoins(ticketFor: { $0 == "first" ? "t_known1" : nil }))
        let now = try XCTUnwrap(ob.item(clientId: take.clientId))
        XCTAssertEqual(now.ticket, "t_known1"); XCTAssertNil(now.joinAfter); XCTAssertNil(try Outbox.request(for: now).join)
    }

    func testAVoiceTakeStillWaitsForItsWords() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let first = try ob.enqueue(MessageDraft(text: "Report"), to: .newTopic(workspace: MockRelay.pilatus))
        let take = try ob.enqueue(try voice("t.m4a", writing: true), to: .newTopic(workspace: MockRelay.pilatus), joinAfter: first.clientId)
        _ = await ob.flush(using: relay)
        let sent = await relay.requests
        XCTAssertEqual(sent.map(\.clientId), [first.clientId], "the voice take leaves once its words are written down")
        XCTAssertNotNil(ob.item(clientId: take.clientId)?.joinMessageId, "but it already knows its first message")
    }

    func testJoinNeedsAReplyToAndNoTicket() {
        var r = SendRequest(to: MockRelay.pilatus, clientId: UUID().uuidString.lowercased(), text: "x")
        r.join = true
        XCTAssertThrowsError(try r.validate())
        r.replyTo = "m_f1rst00000000a01"; XCTAssertNoThrow(try r.validate())
        r.ticket = "t_q3sum1"; XCTAssertThrowsError(try r.validate())
    }
}

final class JoinTakesConversationTests: XCTestCase {
    private let ws = "ws_pilatus001", me = "ph_iphone0001"
    private func text(_ id: String, from: String, to: String, at: String, ticket: String? = nil, body: TextBody, replyTo: String? = nil, cid: String? = nil) -> PhoneMessage {
        PhoneMessage(message: TextMessage(id: id, from: from, to: to, type: "text", createdAt: at, ticket: ticket, body: body, replyTo: replyTo), workspaceName: "Pilatus", deliveredAt: nil, clientId: cid)
    }

    func testAStoredTakeShowsInsideItsNewTopicThenMovesWithIt() {
        var d = ConversationInputs(workspaces: [Workspace(id: ws, name: "Pilatus", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)])
        var takeBody = TextBody(text: "and the hinge", clientId: "c2"); takeBody.join = true
        d.messages = [
            text("m_first", from: me, to: ws, at: "2026-12-16T10:00:00Z", body: TextBody(text: "Fix the fence", clientId: "c1"), cid: "c1"),
            text("m_take", from: me, to: ws, at: "2026-12-16T10:00:05Z", body: takeBody, replyTo: "m_first", cid: "c2"),
        ]
        let s = ConversationBuilder.topics(workspace: ws, d, read: ReadState())
        XCTAssertEqual(s.count, 1, "one starting topic, not two"); XCTAssertTrue(s[0].isStarting)
        XCTAssertEqual(ConversationBuilder.items(.starting(workspace: ws, id: "c1"), d).map(\.id), ["m_first", "m_take"])
        // the workspace acks the first message: both move into the ticket
        d.messages.append(text("m_ack", from: ws, to: me, at: "2026-12-16T10:01:00Z", ticket: "t_new0001", body: TextBody(text: "Got it", update: TextUpdate(kind: "ack", title: "Fence")), replyTo: "m_first"))
        XCTAssertEqual(ConversationBuilder.items(.topic(workspace: ws, ticket: "t_new0001"), d).map(\.id), ["m_first", "m_take"])
        XCTAssertTrue(ConversationBuilder.topics(workspace: ws, d, read: ReadState()).allSatisfy { !$0.isStarting })
    }

    func testAQueuedTakeShowsInItsFirstMessagesTopic() {
        var d = ConversationInputs(workspaces: [Workspace(id: ws, name: "Pilatus", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)])
        let first = OutboxItem(clientId: "c1", phone: me, kind: .send, workspace: ws, createdAt: "2026-12-16T10:00:00Z", text: "Fix the fence")
        var take = OutboxItem(clientId: "c2", phone: me, kind: .send, workspace: ws, createdAt: "2026-12-16T10:00:05Z", text: "and the hinge")
        take.joinAfter = "c1"
        d.outbox = [first, take]
        let s = ConversationBuilder.topics(workspace: ws, d, read: ReadState())
        XCTAssertEqual(s.count, 1); XCTAssertEqual(s.first?.id, .starting(workspace: ws, id: "c1"))
        XCTAssertEqual(ConversationBuilder.items(.starting(workspace: ws, id: "c1"), d).count, 2)
    }
}
