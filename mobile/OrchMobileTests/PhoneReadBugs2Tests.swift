import XCTest
@testable import OrchMobile

/// Bugs found by reading the phone app, second round (state, offline, answering cards). Each test fails on the code
/// before its fix.
final class PhoneReadBugs2Tests: XCTestCase {
    private var dir: URL!

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("read2-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        RelayStub.reset()
    }
    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: dir)
        RelayStub.reset()
    }

    // MARK: 1. General chat: a message of a later day

    /// The workspace stamps a General line with its own day (`body.day`), and a line without one gets the day of its
    /// time on the phone. Either can be later than the phone's "today" (the computer is in another time zone, or its
    /// clock passes 04:00 a little before the phone's). Such a line was in neither half of the split: the chat did not
    /// show it at all until the phone's day caught up.
    func testALineOfALaterDayStillShowsInGeneral() {
        func item(_ id: String, _ day: String) -> ConvItem {
            ConvItem(id: id, at: "2026-11-08T03:59:00Z", side: .them, day: day, text: id)
        }
        let split = ChatDay.split([item("old", "2026-11-07"), item("now", "2026-11-08"), item("ahead", "2026-11-09")], today: "2026-11-08")
        XCTAssertEqual(split.past.map(\.day), ["2026-11-07"])
        XCTAssertEqual(split.today.map(\.id), ["now", "ahead"], "a line the workspace dates one day ahead is shown with today's")
        let shown = split.past.flatMap(\.items).count + split.today.count
        XCTAssertEqual(shown, 3, "every line is in one half")
    }

    // MARK: 2. Send to orch: uploads the relay no longer has

    /// The share extension uploaded the file and left its answer (`.up-<file>.json`). When the relay no longer holds
    /// that upload (`404` on the drop message), the phone forgot its blob ids, read the same answer again and sent the
    /// same gone id on every try: the share stayed "On this phone" for good. Now the gone answer goes too and the
    /// file is uploaded again.
    @MainActor
    func testAShareWhoseUploadIsGoneAtTheRelayGoesUpAgain() async throws {
        let store = SharedDropStore(root: dir.appendingPathComponent("drops"))
        store.setPairedPhone("ph_1")
        let src = dir.appendingPathComponent("note.txt")
        try Data("the offer, page 1".utf8).write(to: src)
        let made = Date(timeIntervalSince1970: 1_800_000_000)
        let drop = try store.write(files: [(src, "note.txt", "public.plain-text")], text: nil, now: made, workspace: "ws_pilatus001",
                                   extensionUpload: true)
        let f = drop.files[0]
        let old = "b_" + String(repeating: "0", count: 16), fresh = "b_" + String(repeating: "1", count: 16)
        store.saveExtensionUpload(SharedUpload(blobId: old, size: f.size, sha256: f.sha256), drop: drop.id, file: f.file)
        // the relay: the old upload is gone, a new one is taken
        RelayStub.answer = { request, body in
            guard request.url?.path == "/v1/phone/send" else { return (500, "{}") }
            if body.contains(old) { return (404, #"{"error":"not_found","message":"Upload the file first (POST /v1/phone/blobs)."}"#) }
            return body.contains(fresh) ? (201, #"{"id":"m_0000000000000001"}"#) : (422, #"{"error":"invalid","message":"no file"}"#)
        }
        let client = RelayStub.client()
        let uploads = Counter()
        let upload: SharedDropSender.Upload = { _, file, _ in
            uploads.add()
            return BlobUpload(blobId: fresh, size: file.size, sha256: file.sha256)
        }
        let later = made.addingTimeInterval(SharedDropStore.extensionWait + 60)   // the extension's own upload had its time

        let first = await SharedDropSender.send(store, as: "ph_1", using: client, workspaces: ["ws_pilatus001"], upload: upload, now: later)
        XCTAssertEqual(first.waiting, [drop.id], "the relay no longer has the extension's upload")
        XCTAssertEqual(uploads.value, 0)

        let second = await SharedDropSender.send(store, as: "ph_1", using: client, workspaces: ["ws_pilatus001"], upload: upload, now: later)
        XCTAssertEqual(uploads.value, 1, "the file goes up again")
        XCTAssertEqual(second.sent, [drop.id], "and the share is sent with the new upload")
        XCTAssertEqual(store.state(drop.id).blobIds[f.file], fresh)
        XCTAssertEqual(store.state(drop.id).badTries, 0, "a gone upload is no refusal of the file")
    }

    // MARK: 3. The saved lists keep a message whole

    /// The phone keeps its last lists on disk (LocalSnapshot) and shows them at the next start. A message's chat and
    /// group fields were left out when it was saved, so after a start a line typed on the dashboard changed sides,
    /// a General line lost its day and a group message was no group message any more. A message older than the first
    /// page is never loaded again, so it stayed that way.
    func testASavedMessageKeepsItsChatAndGroupFields() throws {
        let json = #"""
        {"message": {"id": "m_0000000000000001", "from": "ws_pilatus001", "to": "phones", "type": "text",
                     "created_at": "2026-11-08T10:00:00Z", "ticket": "t_fin14a",
                     "body": {"text": "Tax is filed", "general": true, "by": "you", "via": "dashboard", "phone": "ph_1", "day": "2026-11-08",
                              "group": {"id": "grp_t_fin14a", "host": "ws_pilatus001", "title": "Tax",
                                        "members": [{"ws": "ws_pilatus001", "name": "Finance"}, {"ws": "ws_rigi000001", "name": "Sales"}], "seq": 4},
                              "group_event": {"kind": "joined", "ws": "ws_rigi000001", "name": "Sales"},
                              "origin": {"id": "m_0000000000000009", "from": "ws_rigi000001", "at": "2026-11-08T09:59:00Z"},
                              "echo_of": "m_0000000000000008", "to_person": true,
                              "task": {"delegate": "d1", "ws": "ws_rigi000001", "status": "working"},
                              "shared_files": ["b_0000000000000001"]}},
         "workspace_name": "Finance"}
        """#
        let message = try JSONCoding.decoder.decode(PhoneMessage.self, from: Data(json.utf8))
        let b = message.message.body
        XCTAssertEqual([b.by, b.via, b.phone, b.day], ["you", "dashboard", "ph_1", "2026-11-08"])
        XCTAssertNotNil(b.group); XCTAssertNotNil(b.groupEvent); XCTAssertNotNil(b.origin); XCTAssertNotNil(b.task)

        // as LocalSnapshotStore writes and reads it
        let kept = try JSONDecoder().decode(PhoneMessage.self, from: JSONEncoder().encode(message))
        XCTAssertEqual(kept.message.body.by, "you"); XCTAssertEqual(kept.message.body.via, "dashboard")
        XCTAssertEqual(kept.message.body.day, "2026-11-08")
        XCTAssertEqual(kept.message.body.group, b.group)
        XCTAssertEqual(kept.message.body.origin, b.origin)
        XCTAssertEqual(kept, message, "what is read back is what was saved")
    }

    /// A warning, a sorting line or an Inbox note the phone could not read stays hidden after a start too: the saved
    /// copy still says what it was, so it never turns into a chat bubble.
    func testASavedHiddenNoteStaysHidden() throws {
        for field in [#""tool_alert": {"name": "BAD NAME"}"#, #""sorted": 7"#, #""inbox_view": "x""#] {
            let json = #"{"text": "not for the chat", "# + field + "}"
            let body = try JSONCoding.decoder.decode(TextBody.self, from: Data(json.utf8))
            XCTAssertTrue(body.isSilentResult, field)
            let kept = try JSONDecoder().decode(TextBody.self, from: JSONEncoder().encode(body))
            XCTAssertTrue(kept.isSilentResult, "still hidden after it was saved: " + field)
            XCTAssertEqual(kept, body)
        }
    }

    // MARK: 4. An older result and a fresh review answer (the first round's test could not fail)

    /// `ReviewChangedTests.testAnOlderResultDoesNotCloseAFreshAnswer` reconciled an answer the relay never stored, and
    /// `reconcile` never looks at such an answer: the test passed whatever the rule did. Here the relay stores the
    /// answer first; then an older result must leave it and a newer one must close it.
    @MainActor
    func testAnOlderResultDoesNotCloseAStoredAnswerAndANewerOneDoes() async throws {
        RelayStub.answer = { request, _ in
            request.url?.path == "/v1/phone/answer" ? (201, #"{"id":"m_00000000000000aa"}"#) : (500, "{}")
        }
        let box = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_iphone0001")
        let digest = String(repeating: "a", count: 64)
        let q = try JSONCoding.decoder.decode(Question.self, from: Data(#"""
        {"message": {"schema": "orch.message/1", "id": "m_00000000000000q1", "from": "ws_pilatus001", "to": "phones", "type": "question",
                     "created_at": "2026-11-08T09:00:00Z", "ticket": "t_fin14a",
                     "body": {"question_id": "q1", "text": "Send the offer?", "options": [], "digest": "\#(digest)",
                              "card": {"kind": "draft", "title": "Offer", "then": "It is sent."}}},
         "workspace_name": "Finance"}
        """#.utf8))
        let swiped = ISO8601DateFormatter().date(from: "2026-11-08T10:00:00Z")!
        try box.enqueueAnswer(question: q, answer: "Send it", verdict: ReviewVerdict(verdict: .ok, digest: digest), now: swiped)
        _ = await box.flush(using: RelayStub.client())
        XCTAssertNotNil(box.items.first?.sentMessageId, "the relay stored the answer: only then reconcile looks at it")

        func result(_ id: String, at: String, from: String = "ws_pilatus001") -> PhoneMessage {
            PhoneMessage(message: TextMessage(id: id, from: from, to: "ph_iphone0001", type: "text", createdAt: at, ticket: nil,
                                              body: TextBody(text: "x", reviewResult: ReviewResult(result: "changed")), replyTo: q.id),
                         workspaceName: "Finance")
        }
        box.reconcile(with: [result("m_old", at: "2026-11-08T09:30:00Z")])
        XCTAssertEqual(box.items.count, 1, "a result from before the swipe must not close it")
        box.reconcile(with: [result("m_other", at: "2026-11-08T10:05:00Z", from: "ws_rigi000001")])
        XCTAssertEqual(box.items.count, 1, "nor a result of another workspace")
        box.reconcile(with: [result("m_old", at: "2026-11-08T09:30:00Z"), result("m_new", at: "2026-11-08T10:05:00Z")])
        XCTAssertTrue(box.items.isEmpty, "the result for this answer closes it")
    }
}

/// Counts calls from a `@Sendable` closure.
private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var n = 0
    func add() { lock.lock(); n += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return n }
}

/// A relay that answers from a closure (status, JSON body), for the real `URLSessionRelayClient`.
private final class RelayStub: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) static var answer: (@Sendable (URLRequest, String) -> (Int, String))?
    static func reset() { answer = nil }

    static func client() -> URLSessionRelayClient {
        let c = URLSessionConfiguration.ephemeral
        c.protocolClasses = [RelayStub.self]
        let relay = URL(string: "https://relay.test")!
        return URLSessionRelayClient(base: relay, credentials: Credentials(relay: relay, phoneId: "ph_1", token: "t", phoneName: "T"),
                                     session: URLSession(configuration: c))
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        var body = request.httpBody ?? Data()
        if let stream = request.httpBodyStream {   // URLSession hands a POST body over as a stream
            stream.open(); defer { stream.close() }
            var buf = [UInt8](repeating: 0, count: 16_384)
            while stream.hasBytesAvailable {
                let n = stream.read(&buf, maxLength: buf.count)
                if n <= 0 { break }
                body.append(buf, count: n)
            }
        }
        let (status, text) = Self.answer?(request, String(decoding: body, as: UTF8.self)) ?? (500, "{}")
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: "HTTP/1.1",
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(text.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}
