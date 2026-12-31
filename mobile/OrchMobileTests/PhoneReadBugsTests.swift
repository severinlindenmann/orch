import XCTest
@testable import OrchMobile

/// Four bugs found by reading the phone app's state, offline and chat code (ORCH-5053). Each test failed before its fix.
@MainActor
final class PhoneReadBugsTests: XCTestCase {
    private var dir: URL!

    override func setUp() async throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("read-bugs-" + UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }
    override func tearDown() async throws {
        Outbox.flushAllWrites()
        try? FileManager.default.removeItem(at: dir)
    }

    private func file(_ name: String, bytes: Int = 64) throws -> URL {
        let scratch = dir.appendingPathComponent("scratch", isDirectory: true)
        try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
        let url = scratch.appendingPathComponent(name)
        try Data(repeating: 7, count: bytes).write(to: url)
        return url
    }
    private func outboxFolder() -> URL { dir.appendingPathComponent("outbox", isDirectory: true) }
    private func names(in url: URL) -> Set<String> { Set((try? FileManager.default.contentsOfDirectory(atPath: url.path)) ?? []) }

    // MARK: 1. A media length far outside any real value crashed the chat

    /// What another workspace sends is data: a `duration` no clock can show (the contract's limit is 3600) must not
    /// stop the app. `Int(1e300)` trapped in both clock texts (the video tile and the voice note row).
    func testAMediaLengthFarOutOfRangeNeverCrashesTheClockTexts() throws {
        let json = #"{"blob_id":"b_0000000000000000","kind":"voice","name":"v.m4a","size":9,"mime":"audio/m4a","duration":1e300}"#
        let sent = try JSONCoding.decoder.decode(MessageAttachment.self, from: Data(json.utf8))
        let huge = try XCTUnwrap(sent.duration)
        XCTAssertEqual(MediaClock.text(huge), "99:59:59", "the video tile shows the longest clock it has")
        XCTAssertEqual(MediaClock.text(.greatestFiniteMagnitude), "99:59:59")
        XCTAssertEqual(MediaClock.text(9.3e18), "99:59:59", "just past Int.max")
        XCTAssertEqual(clockText(huge), "5999:59", "the voice note row too")
        XCTAssertEqual(voiceDurationLabel(huge), "5999:59")
        XCTAssertEqual(clockText(-1e300), "00:00")
        XCTAssertEqual(clockText(.infinity), "00:00")
        // real lengths read as before
        XCTAssertEqual(MediaClock.text(24), "0:24")
        XCTAssertEqual(MediaClock.text(3725), "1:02:05")
        XCTAssertEqual(clockText(90), "01:30")
    }

    // MARK: 2. Copied files of a message that never reached the list stayed on the phone for good

    /// A message whose list write failed (phone full) is held in memory with its copied files; when the app is closed
    /// then, or stops between the copy and the write, the folder stays with no item pointing at it. Nothing ever
    /// removed it (up to 25 MB a file) until sign-out. A start now removes item folders the list does not hold.
    func testAStartRemovesItemFoldersTheListDoesNotHold() throws {
        let folder = outboxFolder()
        var box: Outbox? = Outbox(directory: folder, phone: "ph_readbugs0001")
        let kept = try box!.enqueue(MessageDraft(text: "stays", files: [DraftFile(url: try file("a.pdf"), kind: .file, name: "a.pdf", mime: "application/pdf")]),
                                    to: .general(workspace: "ws_pilatus001"))
        box!.flushWrites(); box = nil

        let fm = FileManager.default
        let lost = UUID().uuidString.lowercased()
        try fm.createDirectory(at: folder.appendingPathComponent(lost), withIntermediateDirectories: true)
        try Data(repeating: 1, count: 500).write(to: folder.appendingPathComponent(lost).appendingPathComponent("1-video.mp4"))
        try fm.createDirectory(at: folder.appendingPathComponent("sp"), withIntermediateDirectories: true)   // not an item folder: stays

        // not paired, or the pairing could not be read: nothing is touched
        _ = Outbox(directory: folder, phone: "")
        XCTAssertTrue(names(in: folder).contains(lost))

        let again = Outbox(directory: folder, phone: "ph_readbugs0001")
        XCTAssertEqual(again.items.map(\.clientId), [kept.clientId])
        XCTAssertFalse(names(in: folder).contains(lost), "the folder no item points at is gone")
        XCTAssertTrue(names(in: folder).isSuperset(of: [kept.clientId, "sp", "outbox.json"]), "everything else stays")
        XCTAssertEqual(try Data(contentsOf: again.fileURL(again.items[0], again.items[0].files[0])).count, 64, "a waiting message keeps its file")
    }

    /// A list that cannot be read says nothing about which folders are still needed: they all stay.
    func testAListThatDoesNotReadRemovesNothing() throws {
        let folder = outboxFolder(), fm = FileManager.default
        let lost = UUID().uuidString.lowercased()
        try fm.createDirectory(at: folder.appendingPathComponent(lost), withIntermediateDirectories: true)
        try Data("not json".utf8).write(to: folder.appendingPathComponent("outbox.json"))
        _ = Outbox(directory: folder, phone: "ph_readbugs0001")
        XCTAssertTrue(names(in: folder).contains(lost))
    }

    // MARK: 3. Sign-out left a kept password or token in memory

    /// The value of a key kept with a message waits in memory until the message is sent. Sign-out wiped the queue but
    /// not that value: it stayed for as long as the app ran, under the next person's sign-in too.
    func testSignOutForgetsTheValueOfAKeptKey() throws {
        let box = Outbox(directory: outboxFolder(), phone: "ph_readbugs0001")
        var draft = MessageDraft(text: "use [key stripe]")
        draft.keptKey = KeptKey(name: "stripe", value: "sk-not-a-real-one")
        let item = try box.enqueue(draft, to: .general(workspace: "ws_pilatus001"))
        XCTAssertEqual(KeyCarry.shared.get(item.clientId)?.value, "sk-not-a-real-one")
        box.wipe()
        XCTAssertTrue(box.items.isEmpty)
        XCTAssertNil(KeyCarry.shared.get(item.clientId), "nothing of the old sign-in stays in memory")
    }

    // MARK: 4. With the phone's clock ahead of the computer's, a review answer never closed

    private func reviewQuestion() throws -> Question {
        let body: [String: Any] = ["question_id": "q_readbugs01", "title": "Offer", "text": "Send the offer?", "options": ["ok", "no"],
                                   "review": true, "digest": String(repeating: "ab", count: 32)]
        let message: [String: Any] = ["schema": "orch.msg/1", "id": "m_rq00000000000001", "from": "ws_pilatus001", "to": "phones", "type": "question",
                                      "created_at": "2026-11-15T09:00:00Z", "body": body]
        return try JSONCoding.decoder.decode(Question.self, from: JSONSerialization.data(withJSONObject: ["workspace_name": "Pilatus", "message": message]))
    }
    private func result(_ id: String, at time: String, to q: Question, from workspace: String? = nil) -> PhoneMessage {
        PhoneMessage(message: TextMessage(id: id, from: workspace ?? q.message.from, to: "ph_readbugs0001", type: "text", createdAt: time, ticket: nil,
                                          body: TextBody(text: "x", reviewResult: ReviewResult(result: "changed")), replyTo: q.id), workspaceName: "P")
    }
    /// The same Outbox after the relay stored its one answer (what a send does), read again from its list.
    private func stored(_ box: Outbox) throws -> Outbox {
        box.flushWrites()
        let index = outboxFolder().appendingPathComponent("outbox.json")
        var list = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: index)) as? [[String: Any]])
        XCTAssertEqual(list.count, 1)
        list[0]["sentMessageId"] = "m_answer0000000001"
        try JSONSerialization.data(withJSONObject: list).write(to: index)
        let again = Outbox(directory: outboxFolder(), phone: "ph_readbugs0001")
        XCTAssertEqual(again.items.first?.sentMessageId, "m_answer0000000001")
        return again
    }

    /// A sent review answer stays in the Outbox until the workspace's result for it is listed. "After the answer" was
    /// told by comparing the result's time (the computer's clock) with the swipe's (the phone's): on a phone two
    /// minutes ahead the result always looked older, the answer stayed for good, a "changed" card never came back and
    /// no new answer could be queued. The answer now remembers the newest result listed when it was queued.
    func testAResultClosesTheAnswerOfAPhoneWhoseClockIsAhead() throws {
        let q = try reviewQuestion()
        let verdict = ReviewVerdict(verdict: .ok, digest: try XCTUnwrap(q.message.body.digest))
        let phoneNow = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-01T10:02:00Z"))   // the computer says 10:00
        let first = result("m_res0000000000001", at: "2026-12-01T09:00:00Z", to: q)             // an earlier round: "changed"

        let queued = Outbox(directory: outboxFolder(), phone: "ph_readbugs0001")
        try queued.enqueueAnswer(question: q, answer: "Send it", verdict: verdict, known: [first], now: phoneNow)
        let box = try stored(queued)

        box.reconcile(with: [first])
        XCTAssertEqual(box.items.count, 1, "the result of the round before does not close the new answer")
        box.reconcile(with: [first, result("m_res0000000000009", at: "2026-12-01T10:00:20Z", to: q, from: "ws_other0001")])
        XCTAssertEqual(box.items.count, 1, "nor does another workspace's")
        box.reconcile(with: [first, result("m_res0000000000002", at: "2026-12-01T10:00:20Z", to: q)])
        XCTAssertTrue(box.items.isEmpty, "the workspace's result for this answer closes it, whatever the phone's clock says")
    }

    /// An answer queued without the list (and one an older version queued) keeps the rule it had: an older result stays out.
    func testAnAnswerQueuedWithoutTheListKeepsTheOldRule() throws {
        let q = try reviewQuestion()
        let queued = Outbox(directory: outboxFolder(), phone: "ph_readbugs0001")
        try queued.enqueueAnswer(question: q, answer: "Send it", verdict: ReviewVerdict(verdict: .ok, digest: try XCTUnwrap(q.message.body.digest)),
                                 now: try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-12-01T10:00:00Z")))
        let box = try stored(queued)
        XCTAssertNil(box.items[0].resultBefore)
        box.reconcile(with: [result("m_res0000000000001", at: "2026-12-01T09:00:00Z", to: q)])
        XCTAssertEqual(box.items.count, 1, "an older result must not close it")
        box.reconcile(with: [result("m_res0000000000002", at: "2026-12-01T10:00:20Z", to: q)])
        XCTAssertTrue(box.items.isEmpty)
    }
}
