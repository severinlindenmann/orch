import XCTest
@testable import OrchMobile

/// ORCH-4238, the rest of "redraw only what changed": kept text work, last contact apart from the lists, a live stream
/// that comes back by itself, and a typed text that outlives the app.
@MainActor
final class PhoneSpeedRestTests: XCTestCase {
    private func folder() -> URL {
        let d = FileManager.default.temporaryDirectory.appendingPathComponent("speedrest-\(UUID().uuidString)/outbox")
        addTeardownBlock { try? FileManager.default.removeItem(at: d.deletingLastPathComponent()) }
        return d
    }
    private func model(_ dir: URL) -> AppModel {
        AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
    }

    // MARK: text parsed once and kept

    func testATextIsWorkedOutOnceAndOldOnesGo() {
        let memo = TextMemo<Int, Int>(limit: 10)
        var made = 0
        func get(_ n: Int) -> Int { memo.value(n) { made += 1; return n * 2 } }
        XCTAssertEqual(get(1), 2); XCTAssertEqual(get(1), 2)
        XCTAssertEqual(made, 1)
        for n in 2...19 { _ = get(n); _ = get(1) }   // 1 stays in use
        XCTAssertLessThanOrEqual(memo.count, 20, "never more than twice the limit")
        made = 0; _ = get(1)
        XCTAssertEqual(made, 0, "what is in use stays")
        for n in 100..<130 { _ = get(n) }
        made = 0; _ = get(2)
        XCTAssertEqual(made, 1, "what was not used for long went")
    }

    func testKeptLinksFollowTheTicketsFiles() {
        let text = "Read plan-\(UUID().uuidString.prefix(6)).pdf first"
        let name = String(text.split(separator: " ")[1])
        let file = TicketSnapshot.Attachment(kind: "file", blobId: "blob_1", name: name)
        XCTAssertFalse(MarkdownBlocks.inline(text).runs.contains { $0.link != nil })
        XCTAssertTrue(MarkdownBlocks.inline(text, attachments: [file]).runs.contains { $0.link != nil }, "the file came later: its name is a link now")
        PerfCount.reset()
        _ = MarkdownBlocks.inline(text, attachments: [file]); _ = MarkdownBlocks.inline(text)
        XCTAssertEqual(PerfCount.value(.markdownParse), 0)
    }

    // MARK: last contact

    private func workspace(_ seen: String?, name: String = "Marketing") -> Workspace {
        Workspace(id: "ws_a", name: name, description: nil, tags: [], online: seen != nil, lastSeen: seen, openQuestions: 0)
    }

    func testOnlyLastContactAndOnlineAreLeftOutOfTheComparison() {
        XCTAssertTrue(workspace("2026-12-25T10:00:00Z").sameExceptContact(workspace(nil)))
        XCTAssertFalse(workspace(nil).sameExceptContact(workspace(nil, name: "Sales")))
    }

    func testAMovedLastContactShowsOnlineWithoutAListChange() async throws {
        let seen = Words("2026-12-01T08:00:00Z")
        let dir = folder(), m = try live(dir) { path in
            path == "/v1/phone/workspaces"
                ? (200, Data(#"{"items":[{"id":"ws_a","name":"Marketing","tags":[],"online":false,"last_seen":"\#(seen.value)","open_questions":0}]}"#.utf8)) : nil
        }
        await m.refresh(retry: false)
        XCTAssertEqual(m.presence(of: "ws_a").isOnline, false)
        XCTAssertEqual(m.workspaceSummaries.first?.presence.isOnline, false)
        let before = m.contentRevision
        seen.value = ISO8601DateFormatter().string(from: Date())
        await m.refresh(retry: false, quiet: true)
        XCTAssertEqual(m.contentRevision, before, "no list changed")
        XCTAssertTrue(m.presence(of: "ws_a").isOnline, "but the dot is green")
        m.clock = { Date().addingTimeInterval(61) }
        XCTAssertEqual(m.workspaceSummaries.first?.presence.isOnline, true)
        m.dropSummaryMemoForTests()
        XCTAssertEqual(m.workspaceSummaries.first?.presence.isOnline, true, "also when the list is built anew")
        m.persistForBackground()
        let kept = LocalSnapshotStore.load(from: LocalSnapshotStore.url(besideOutbox: dir), phoneId: "ph_speedrest1")
        XCTAssertEqual(kept?.workspaces.first?.lastSeen, seen.value, "leaving the app keeps the newest one")
    }

    // MARK: the live stream comes back

    /// A model on a stub relay: `answer` per path, else an empty list.
    private func live(_ dir: URL, _ answer: @escaping @Sendable (String) -> (Int, Data)?) throws -> AppModel {
        StubProtocol.handler = { @Sendable req in answer(req.url?.path ?? "") ?? (200, Data(#"{"items":[]}"#.utf8)) }
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_speedrest1", token: "orn_speedrest", phoneName: "Test"))
        addTeardownBlock { @MainActor in Keychain.delete() }
        UserDefaults.standard.set(true, forKey: AppModel.installedMarkerKey)
        return AppModel(useMock: false, session: StubProtocol.session(), outboxDirectory: dir,
                        speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
    }

    func testTheLiveStreamComesBackAfterManyFailures() async throws {
        let calls = Counter()
        let event = "id: c9\nevent: msg\ndata: {\"cursor\":\"c9\",\"workspace_name\":\"M\",\"message\":{\"schema\":\"orch.msg/2\",\"id\":\"m_1234567890abcdef\"}}\n\n"
        let m = try live(folder()) { path in
            guard path == "/v1/feed/live" else { return nil }
            let n = calls.next()
            return n <= 12 ? ([503, 429, 404][n % 3], Data()) : (200, Data(event.utf8))
        }
        m.feedState = true; m.liveBatchDelay = .zero; m.livePause = { _ in .milliseconds(2) }
        let stream = Task { await m.followFeedLive() }
        for _ in 0..<200 where m.feedCursor != "c9" { try await Task.sleep(for: .milliseconds(20)) }
        stream.cancel()
        XCTAssertEqual(m.feedCursor, "c9", "the item after 12 failures arrived")
        XCTAssertGreaterThan(calls.value, 12)
        await stream.value
        XCTAssertFalse(m.liveUp)
    }

    func testThePauseGrowsToAMinute() {
        XCTAssertEqual((0...7).map { AppModel.livePause(after: $0) }, [2, 4, 8, 16, 32, 60, 60, 60].map { .seconds($0) })
        XCTAssertEqual(AppModel.livePause(after: 10_000), .seconds(60))
    }

    /// Changed by the test, read on the URL loading thread.
    private final class Words: @unchecked Sendable {
        private let lock = NSLock(); private var kept: String
        init(_ s: String) { kept = s }
        var value: String {
            get { lock.lock(); defer { lock.unlock() }; return kept }
            set { lock.lock(); kept = newValue; lock.unlock() }
        }
    }
    private final class Counter: @unchecked Sendable {
        private let lock = NSLock(); private var n = 0
        func next() -> Int { lock.lock(); defer { lock.unlock() }; n += 1; return n }
        var value: Int { lock.lock(); defer { lock.unlock() }; return n }
    }

    // MARK: a typed text outlives the app

    private let chat = DraftStore.Key(target: .topic(workspace: "ws_a", ticket: "t_1"))

    func testATypedTextIsThereAfterTheAppWasKilled() async throws {
        let dir = folder(), first = DraftStore(besideOutbox: dir, delay: .milliseconds(20))
        first[chat] = "Please ch"
        first[chat] = "Please check the tot"
        first[.init(target: .newTopic(workspace: "ws_a"))] = "New one"
        first[.init(target: .topic(workspace: "ws_a", ticket: "t_1"), group: GroupKey(host: "ws_a", id: "g1"))] = "For the group"
        try await Task.sleep(for: .milliseconds(200))   // nobody said "save": the app is simply gone
        let again = DraftStore(besideOutbox: dir)
        XCTAssertEqual(again[chat], "Please check the tot")
        XCTAssertEqual(again[.init(target: .newTopic(workspace: "ws_a"))], "New one")
        XCTAssertEqual(again[.init(target: .topic(workspace: "ws_a", ticket: "t_1"), group: GroupKey(host: "ws_a", id: "g1"))], "For the group")
        XCTAssertNil(again[.init(target: .general(workspace: "ws_a"))])
    }

    func testASentTextDoesNotComeBack() {
        let dir = folder(), store = DraftStore(besideOutbox: dir)
        store[chat] = "Sent"; store.saveNow()
        store[chat] = nil
        XCTAssertNil(DraftStore(besideOutbox: dir)[chat])
        store[chat] = ""
        XCTAssertNil(store[chat], "an emptied field is no draft")
    }

    func testATextWithATokenIsNeverWrittenToTheDisk() throws {
        let dir = folder(), store = DraftStore(besideOutbox: dir), secret = "ghp_" + String(repeating: "a1B2", count: 9)
        let general = DraftStore.Key(target: .general(workspace: "ws_a"))
        store[general] = "A plain text"
        store[chat] = "use "; store.saveNow()
        store[chat] = "use \(secret) for it"; store.saveNow()
        DraftStore.flush()
        XCTAssertEqual(store[chat], "use \(secret) for it", "it stays in the field while the app runs")
        let file = dir.deletingLastPathComponent().appendingPathComponent("outbox-drafts.json")
        XCTAssertFalse(try String(contentsOf: file, encoding: .utf8).contains(secret))
        let again = DraftStore(besideOutbox: dir)
        XCTAssertNil(again[chat]); XCTAssertEqual(again[general], "A plain text")
        XCTAssertEqual(try file.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    func testSigningOutRemovesTypedTexts() async {
        let dir = folder(), store = DraftStore(besideOutbox: dir)
        store[chat] = "Mine"; store.saveNow(); store.wipe()
        XCTAssertNil(store[chat]); XCTAssertNil(DraftStore(besideOutbox: dir)[chat])
        let m = model(dir)
        m.drafts[chat] = "Mine"
        await m.signOut()
        XCTAssertNil(m.drafts[chat]); XCTAssertNil(DraftStore(besideOutbox: dir)[chat])
    }
}
