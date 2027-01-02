import XCTest
@testable import OrchMobile

/// ORCH-3540: two or three tickets, files or voice notes leave in seconds. A big upload never holds another ticket, a
/// ticket keeps its own order, and a new topic is handed over as soon as it is saved on the phone.
@MainActor
final class QuickCaptureTests: XCTestCase {
    var dir: URL!, scratch: URL!
    override func setUp() async throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("qc-" + UUID().uuidString)
        scratch = FileManager.default.temporaryDirectory.appendingPathComponent("qcs-" + UUID().uuidString)
        for d in [dir!, scratch!] { try FileManager.default.createDirectory(at: d, withIntermediateDirectories: true) }
        UserDefaults.standard.removeObject(forKey: "mockFail")
    }
    override func tearDown() async throws { try? FileManager.default.removeItem(at: dir); try? FileManager.default.removeItem(at: scratch) }

    private func video(_ name: String = "clip.mov", bytes: Int = 2_000_000) -> DraftFile {
        let u = scratch.appendingPathComponent(name); try! Data(repeating: 7, count: bytes).write(to: u)
        return DraftFile(url: u, kind: .file, name: name, mime: "video/quicktime")
    }
    /// Waits (max 5 s) until `done` holds.
    private func until(_ done: () async -> Bool) async -> Bool {
        for _ in 0..<500 { if await done() { return true }; try? await Task.sleep(for: .milliseconds(10)) }
        return false
    }

    func testLanes() throws {
        let ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let a = try ob.enqueue(MessageDraft(text: "a"), to: .newTopic(workspace: MockRelay.pilatus))
        let b = try ob.enqueue(MessageDraft(text: "b"), to: .newTopic(workspace: MockRelay.pilatus))
        let t1 = try ob.enqueue(MessageDraft(text: "c"), to: .topic(workspace: MockRelay.pilatus, ticket: "t_q3sum1"))
        let t2 = try ob.enqueue(MessageDraft(text: "d"), to: .topic(workspace: MockRelay.pilatus, ticket: "t_q3sum1"))
        let g = try ob.enqueue(MessageDraft(text: "e"), to: .general(workspace: MockRelay.pilatus))
        XCTAssertNotEqual(Outbox.lane(of: a), Outbox.lane(of: b), "every new topic is its own lane")
        XCTAssertEqual(Outbox.lane(of: t1), Outbox.lane(of: t2), "one ticket keeps its order")
        XCTAssertNotEqual(Outbox.lane(of: g), Outbox.lane(of: t1))
        let big = try ob.enqueue(MessageDraft(files: [video()]), to: .newTopic(workspace: MockRelay.pilatus))
        XCTAssertGreaterThan(Outbox.pendingUploadBytes(big), Outbox.bigUploadBytes)
        XCTAssertEqual(Outbox.pendingUploadBytes(a), 0)
    }

    func testABigVideoDoesNotHoldTheQuickTicketsBehindIt() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        defer { Task { await relay.holdUploads(false) } }
        let slow = try ob.enqueue(MessageDraft(text: "Video of the broken checkout", files: [video()]), to: .newTopic(workspace: MockRelay.reports))
        let quick = try ob.enqueue(MessageDraft(text: "Call the bank about the fee"), to: .newTopic(workspace: MockRelay.pilatus))
        await relay.holdUploads(true)
        let pass = Task { await ob.flush(using: relay) }
        let quickWent = await until { await relay.requests.contains { $0.clientId == quick.clientId } }
        XCTAssertTrue(quickWent, "the quick ticket left while the video was still uploading")
        var sent = await relay.requests
        XCTAssertFalse(sent.contains { $0.clientId == slow.clientId }, "the video is still on its way")
        await relay.holdUploads(false)
        let events = await pass.value
        sent = await relay.requests
        XCTAssertEqual(sent.map(\.clientId), [quick.clientId, slow.clientId])
        XCTAssertEqual(events.compactMap { if case .sent(let c, _, _) = $0 { c } else { nil } }.sorted(), [quick.clientId, slow.clientId].sorted())
    }

    func testASecondFlushDuringABigUploadSendsTheNewTicketAndNeverUploadsTwice() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let slow = try ob.enqueue(MessageDraft(files: [video()]), to: .newTopic(workspace: MockRelay.reports))
        defer { Task { await relay.holdUploads(false) } }
        await relay.holdUploads(true)
        let pass = Task { await ob.flush(using: relay) }
        let uploading = await until { await relay.uploadCalls == 1 }
        XCTAssertTrue(uploading)
        let next = try ob.enqueue(MessageDraft(text: "Second ticket"), to: .newTopic(workspace: MockRelay.reports))
        let ev = await ob.flush(using: relay)             // returns without waiting for the video
        XCTAssertEqual(ev.compactMap { if case .sent(let c, _, _) = $0 { c } else { nil } }, [next.clientId])
        let calls = await relay.uploadCalls; XCTAssertEqual(calls, 1, "the running upload is left to its own pass")
        await relay.holdUploads(false)
        _ = await pass.value
        let sent = await relay.requests
        XCTAssertEqual(sent.filter { $0.clientId == slow.clientId }.count, 1)
        let after = await relay.uploadCalls; XCTAssertEqual(after, 1)
    }

    func testOneTicketKeepsItsOrderBehindItsOwnUpload() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let target = SendTarget.topic(workspace: MockRelay.pilatus, ticket: "t_q3sum1")
        let first = try ob.enqueue(MessageDraft(text: "the video", files: [video()]), to: target)
        let second = try ob.enqueue(MessageDraft(text: "and one more thing"), to: target)
        defer { Task { await relay.holdUploads(false) } }
        await relay.holdUploads(true)
        let pass = Task { await ob.flush(using: relay) }
        _ = await until { await relay.uploadCalls == 1 }
        try? await Task.sleep(for: .milliseconds(100))
        var sent = await relay.requests
        XCTAssertTrue(sent.isEmpty, "a ticket's later message waits for its earlier one")
        await relay.holdUploads(false)
        _ = await pass.value
        sent = await relay.requests
        XCTAssertEqual(sent.map(\.clientId), [first.clientId, second.clientId])
    }

    func testOfflineStopsEveryLaneAndSaysItOnce() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        await relay.setOffline(true)
        _ = try ob.enqueue(MessageDraft(text: "Video", files: [video()]), to: .newTopic(workspace: MockRelay.reports))
        _ = try ob.enqueue(MessageDraft(text: "one"), to: .newTopic(workspace: MockRelay.pilatus))
        _ = try ob.enqueue(MessageDraft(text: "two"), to: .newTopic(workspace: MockRelay.pilatus))
        let ev = await ob.flush(using: relay)
        XCTAssertEqual(ev, [.offline])
        XCTAssertEqual(ob.items.count, 3); XCTAssertTrue(ob.items.allSatisfy(\.isWaiting), "everything stays in the outbox")
        await relay.setOffline(false)
        let again = await ob.flush(using: relay)
        XCTAssertEqual(again.filter { if case .sent = $0 { true } else { false } }.count, 3, "all three go once the network is back")
    }

    /// The New topic screen goes on as soon as the message is saved on the phone: the placeholder shows at once, the
    /// upload runs in the back, and three tickets in a row never wait for each other.
    func testThreeNewTopicsInARowAreHandedOverAtOnce() async throws {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let relay = try XCTUnwrap(m.mock)
        defer { Task { await relay.holdUploads(false) } }
        await relay.holdUploads(true)
        let target = SendTarget.newTopic(workspace: MockRelay.reports)
        var items: [OutboxItem] = []
        for draft in [MessageDraft(text: "Broken checkout", files: [video()]), MessageDraft(text: "Call the bank about the fee"), MessageDraft(text: "Invoice CSV export")] {
            let item = try await m.send(draft, to: target, wait: false)
            XCTAssertNil(item.sentMessageId, "handed over before the relay answered")
            let topics = m.workspaceSummaries.first { $0.id == MockRelay.reports }?.topics ?? []
            XCTAssertTrue(topics.contains { $0.id == .starting(workspace: MockRelay.reports, id: item.clientId) }, "shows at once as a placeholder")
            items.append(item)
        }
        let (a, b, c) = (items[0], items[1], items[2])
        let quickGone = await until { await relay.requests.filter { [b.clientId, c.clientId].contains($0.clientId) }.count == 2 }
        XCTAssertTrue(quickGone, "the two text tickets left while the video uploads")
        await relay.holdUploads(false)
        let allGone = await until { await relay.requests.contains { $0.clientId == a.clientId } }
        XCTAssertTrue(allGone, "the video follows in the back")
        _ = await until { m.outbox.items.allSatisfy { $0.sentMessageId != nil } }   // let the back pass end before tearDown
    }

    /// A small text before a video in one ticket: the whole ticket runs beside the other tickets, in its own order.
    func testATicketWithAVideoLaterInItRunsBesideTheOthers() async throws {
        let relay = MockRelay(latency: .zero), ob = Outbox(directory: dir, phone: "ph_iphone0001")
        let target = SendTarget.topic(workspace: MockRelay.pilatus, ticket: "t_q3sum1")
        let text = try ob.enqueue(MessageDraft(text: "here comes the video"), to: target)
        let clip = try ob.enqueue(MessageDraft(files: [video()]), to: target)
        let other = try ob.enqueue(MessageDraft(text: "Another ticket"), to: .newTopic(workspace: MockRelay.reports))
        defer { Task { await relay.holdUploads(false) } }
        await relay.holdUploads(true)
        let pass = Task { await ob.flush(using: relay) }
        let went = await until { await relay.requests.contains { $0.clientId == other.clientId } }
        XCTAssertTrue(went, "the other ticket does not wait for the video")
        await relay.holdUploads(false)
        _ = await pass.value
        let sent = await relay.requests.map(\.clientId)
        XCTAssertLessThan(sent.firstIndex(of: text.clientId)!, sent.firstIndex(of: clip.clientId)!, "the ticket keeps its order")
    }
}
