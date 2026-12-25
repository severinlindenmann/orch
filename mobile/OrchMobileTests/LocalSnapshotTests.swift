import XCTest
@testable import OrchMobile

@MainActor
final class LocalSnapshotTests: XCTestCase {
    private let phone = "ph_iphone0001"   // the id the in-process mock hands out
    private var dir: URL!
    private var defaults: UserDefaults!

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("snap-\(UUID().uuidString)").appendingPathComponent("outbox")
        let name = "snap-\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: name)!; defaults.removePersistentDomain(forName: name)
        defaults.set(true, forKey: AppModel.installedMarkerKey)
        defaults.set(false, forKey: AppModel.signedOnlyKey)   // the sample rows carry no envelope (ORCH-2764: on by default)
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: phone, token: "orn_snap", phoneName: "Test"))
    }
    override func tearDown() {
        Keychain.delete(); StubProtocol.failNext = 0
        try? FileManager.default.removeItem(at: dir.deletingLastPathComponent())
    }

    private var snapshotURL: URL { LocalSnapshotStore.url(besideOutbox: dir) }
    private func model(mock: Bool = true) -> AppModel {
        AppModel(useMock: mock, session: StubProtocol.session(), voiceMode: .scripted, outboxDirectory: dir,
                 speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false, defaults: defaults)
    }
    /// A model that loaded from the mock relay and wrote its snapshot.
    private func filledModel() async -> AppModel {
        let m = model()
        await m.refresh()
        XCTAssertFalse(m.workspaces.isEmpty)
        m.persistSnapshotNow()
        LocalSnapshotStore.flush(at: snapshotURL)
        return m
    }

    /// Quitting within the 2 s debounce must not lose the change: leaving the foreground writes snapshot and outbox index at once.
    func testLeavingTheForegroundWritesSnapshotAndOutboxAtOnce() async throws {
        let m = model()
        await m.refresh()
        let before = try? Data(contentsOf: snapshotURL)
        XCTAssertNil(before, "the 2 s debounce has not written yet")
        _ = try m.outbox.enqueue(MessageDraft(text: "queued before the app was suspended"), to: .general(workspace: m.workspaces[0].id))
        m.persistForBackground()
        LocalSnapshotStore.flush(at: snapshotURL); Outbox.flushAllWrites()
        XCTAssertNotNil(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone))
        let index = try Data(contentsOf: dir.appendingPathComponent("outbox.json"))
        XCTAssertTrue(String(decoding: index, as: UTF8.self).contains("queued before the app was suspended"))
    }

    func testRoundTrip() async throws {
        let m = await filledModel()
        let s = try XCTUnwrap(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone))
        XCTAssertEqual(s.workspaces, m.workspaces)
        XCTAssertEqual(s.questions, m.questions)
        XCTAssertEqual(s.messages, m.messages)
        XCTAssertEqual(s.updates, m.updates)
        XCTAssertEqual(s.version, LocalSnapshot.currentVersion)
    }

    func testColdModelShowsRowsBeforeAnyNetworkCall() async {
        let filled = await filledModel()
        StubProtocol.seen = []
        let cold = model(mock: false)   // real client against a stub that is never called
        await cold.restored()
        XCTAssertEqual(cold.workspaces, filled.workspaces)
        XCTAssertEqual(cold.messages, filled.messages)
        XCTAssertFalse(cold.groups.groups.isEmpty && !filled.groups.groups.isEmpty)
        XCTAssertFalse(cold.hasLoaded, "the connection may still say Checking")
        XCTAssertTrue(cold.restoredFromSnapshot)
        XCTAssertFalse(cold.showsLoadingPlaceholder, "rows replace the loading skeleton")
        XCTAssertTrue(StubProtocol.seen.isEmpty)
        XCTAssertFalse(cold.workspaceSummaries.isEmpty)
    }

    func testFailingRefreshKeepsTheRows() async {
        let filled = await filledModel()
        let cold = model(mock: false)
        await cold.restored()
        cold.retryDelay = .milliseconds(10)
        StubProtocol.failNext = 100
        await cold.refresh()
        XCTAssertNotNil(cold.message)
        XCTAssertEqual(cold.workspaces, filled.workspaces)
        XCTAssertEqual(cold.messages, filled.messages)
        XCTAssertFalse(cold.showsLoadingPlaceholder)
    }

    func testSuccessfulRefreshMergesMessagesAndKeepsOlderOnes() async {
        let filled = await filledModel()
        let cold = model(mock: false)
        await cold.restored()
        StubProtocol.handler = { _ in (200, Data(#"{"items":[]}"#.utf8)) }
        let before = cold.messages.count
        XCTAssertGreaterThan(before, 0)
        await cold.refresh()
        XCTAssertEqual(cold.messages.count, before, "an empty page never removes known messages")
        XCTAssertEqual(cold.messages, filled.messages)
    }

    /// The token stops working between two calls of one load: the 401 on `/messages` signs out, and the rest of that load
    /// must not clear the signed-out line or mark the lists loaded.
    func testUnauthorizedMessagesPageSignsOutAndKeepsTheLine() async throws {
        let m = model(mock: false)
        _ = try m.outbox.enqueue(MessageDraft(text: "waiting"), to: .general(workspace: MockRelay.pilatus))
        StubProtocol.handler = { r in r.url?.path == "/v1/phone/messages" ? (401, Data(#"{"error":"unauthorized","message":"no"}"#.utf8)) : (200, Data(#"{"items":[]}"#.utf8)) }
        await m.refresh()
        XCTAssertEqual(m.phase, .onboarding)
        XCTAssertNil(m.credentials); XCTAssertTrue(m.outbox.items.isEmpty)
        XCTAssertFalse(m.hasLoaded)
        XCTAssertEqual(m.message, RelayError.unauthorized.localizedDescription + " 1 message waiting on this phone was not sent.")
        XCTAssertFalse(StubProtocol.seen.contains { $0.url?.path == "/v1/phone/send" }, "nothing is sent after the sign-out")
    }

    func testSignOutDeletesTheFile() async {
        let m = await filledModel()
        XCTAssertTrue(FileManager.default.fileExists(atPath: snapshotURL.path))
        await m.signOut()
        LocalSnapshotStore.flush(at: snapshotURL)
        XCTAssertFalse(FileManager.default.fileExists(atPath: snapshotURL.path))
    }

    func testAnotherPhonesSnapshotIsIgnoredAndDeleted() async {
        _ = await filledModel()
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_other00002", token: "orn_x", phoneName: "Other"))
        let m = model(mock: false)
        await m.restored()
        XCTAssertTrue(m.workspaces.isEmpty)
        XCTAssertTrue(m.messages.isEmpty)
        XCTAssertFalse(m.restoredFromSnapshot)
        LocalSnapshotStore.flush(at: snapshotURL)
        XCTAssertFalse(FileManager.default.fileExists(atPath: snapshotURL.path))
    }

    func testCorruptFileIsIgnoredAndDeleted() async throws {
        try FileManager.default.createDirectory(at: dir.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("not json".utf8).write(to: snapshotURL)
        let m = model(mock: false)
        await m.restored()
        XCTAssertTrue(m.workspaces.isEmpty)
        XCTAssertFalse(FileManager.default.fileExists(atPath: snapshotURL.path))
    }

    func testCursorSurvivesWhenTheListWasNotCut() async throws {
        let m = await filledModel()
        var s = try XCTUnwrap(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone))
        s.messagesNext = "cursor"
        LocalSnapshotStore.save(s, to: snapshotURL)
        LocalSnapshotStore.flush(at: snapshotURL)
        let cold = model(mock: false)
        await cold.restored()
        XCTAssertEqual(cold.messagesNext, "cursor", "an uncut list keeps its cursor")
        XCTAssertLessThanOrEqual(m.messages.count, LocalSnapshot.messageLimit)
    }

    func testSnapshotFileIsProtectedAndSitsBesideTheOutbox() async {
        _ = await filledModel()
        XCTAssertEqual(snapshotURL.deletingLastPathComponent(), dir.deletingLastPathComponent())
        XCTAssertNotEqual(snapshotURL.deletingLastPathComponent(), dir)
    }

    // MARK: ORCH-3535 (issue 4459): the feed cursor, its fold and downloaded files survive a start

    func testAColdStartReadsTheFeedOnFromTheKeptCursor() async throws {
        let m = model()
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(MockV2.seed() + [MockV2.request()])
        await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil
        await m.refresh()
        let cursor = try XCTUnwrap(m.feedCursor)
        XCTAssertNotNil(m.v2.requests[MockV2.requestId])
        m.persistSnapshotNow(); LocalSnapshotStore.flush(at: snapshotURL)
        let s = try XCTUnwrap(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone))
        XCTAssertEqual(s.feed?.cursor, cursor)
        XCTAssertEqual(s.feed?.fold, m.v2, "the fold round-trips")

        StubProtocol.seen = []
        StubProtocol.handler = { _ in (200, Data(#"{"items":[]}"#.utf8)) }
        let cold = model(mock: false)
        await cold.restored()
        XCTAssertEqual(cold.feedCursor, cursor)
        XCTAssertEqual(cold.v2, m.v2, "the cards are there before any network call")
        await cold.refresh()
        let reads = StubProtocol.seen.filter { $0.url?.path == "/v1/feed" }
        XCTAssertFalse(reads.isEmpty)
        XCTAssertTrue(reads.allSatisfy { ($0.url?.query ?? "").split(separator: "&").contains("after=\(cursor)") }, "never again from the start")
        XCTAssertNotNil(cold.v2.requests[MockV2.requestId], "the kept fold stays")
    }

    func testAFoldThatNoLongerDecodesIsDroppedAloneAndTheFeedIsReadFromTheStart() async throws {
        _ = await filledModel()
        let data = try Data(contentsOf: snapshotURL)
        var obj = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        obj["feed"] = ["cursor": "c9", "fold": ["commands": 7]]
        try JSONSerialization.data(withJSONObject: obj).write(to: snapshotURL)
        let s = try XCTUnwrap(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone), "the rest of the snapshot stays")
        XCTAssertEqual(s.feed?.cursor, "c9")
        XCTAssertNil(s.feed?.fold)
        let cold = model(mock: false)
        await cold.restored()
        XCTAssertNil(cold.feedCursor, "a cursor without its fold is not used")
        XCTAssertFalse(cold.workspaces.isEmpty)
    }

    func testDownloadedFilesStayOnDiskBetweenStartsAndGoOnSignOut() async throws {
        let blobs = BlobDiskCache.directory(besideOutbox: dir)
        let m = model()
        BlobDiskCache.write(Data("png".utf8), id: "b_kept0001", in: blobs)
        let got = await m.blob("b_kept0001")
        XCTAssertEqual(got, Data("png".utf8), "read from disk, no download")
        XCTAssertNil(BlobDiskCache.file("../x", in: blobs), "only blob ids name a file")
        XCTAssertNil(BlobDiskCache.file("", in: blobs))
        await m.signOut()
        XCTAssertFalse(FileManager.default.fileExists(atPath: blobs.path))
    }

    // MARK: ORCH-5789: the kept lists are read off the main thread

    func testLeavingTheAppWhileTheKeptListsAreStillReadNeverWritesEmptyOnes() async throws {
        let filled = await filledModel()
        let cold = model(mock: false)
        XCTAssertTrue(cold.workspaces.isEmpty, "the read is not on the main thread")
        XCTAssertTrue(cold.showsLoadingPlaceholder)
        cold.persistForBackground()
        LocalSnapshotStore.flush(at: snapshotURL)
        XCTAssertEqual(LocalSnapshotStore.load(from: snapshotURL, phoneId: phone)?.workspaces, filled.workspaces)
        await cold.restored()
        XCTAssertEqual(cold.workspaces, filled.workspaces)
    }

    func testSigningOutWhileTheKeptListsAreStillReadShowsNoneOfThem() async {
        _ = await filledModel()
        let cold = model()
        await cold.signOut()
        await cold.restored()
        try? await Task.sleep(for: .milliseconds(300))
        XCTAssertTrue(cold.workspaces.isEmpty); XCTAssertTrue(cold.messages.isEmpty)
        XCTAssertFalse(cold.restoredFromSnapshot)
    }
}
