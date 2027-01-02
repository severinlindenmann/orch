import CryptoKit
import XCTest
@testable import OrchMobile

/// Send to orch (ORCH-4004, built on the share spike ORCH-4003): the share extension's copy into the app group, the
/// app's upload and its one drop message to the workspace's Inbox, and the workspace's ack that frees the phone's copy.
final class SharedDropTests: XCTestCase {
    private var dir: URL!
    private let ws = MockRelay.pilatus

    override func setUpWithError() throws {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("drops-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }
    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: dir) }

    private func paired(_ phone: String = "ph_1") -> SharedDropStore {
        let store = SharedDropStore(root: dir.appendingPathComponent("drops"))
        store.setPairedPhone(phone)
        return store
    }

    /// A JPEG-like file with an Exif block that holds a GPS position: the copy must keep every byte.
    private func photo(_ name: String = "IMG_0001.HEIC", size: Int = 4096) throws -> URL {
        var bytes = Data([0xFF, 0xD8, 0xFF, 0xE1]) + Data("Exif\0\0GPS 47.3769N 8.5417E 2026:12:09 14:02".utf8)
        bytes += Data((0..<size).map { UInt8($0 % 251) })
        let url = dir.appendingPathComponent("src-\(UUID().uuidString)-" + name)
        try bytes.write(to: url)
        return url
    }

    // MARK: The extension's copy

    func testTheExtensionsCopyKeepsEveryByteAndShowsOnlyWhenComplete() throws {
        let store = paired()
        let src = try photo()
        let drop = try store.write(files: [(src, "IMG_0001.HEIC", "public.heic")], text: "  for the kitchen ticket ", workspace: ws,
                                   ticket: "t_kitch01", ticketLabel: "PIL-12 Kitchen offer")
        XCTAssertEqual(drop.text, "for the kitchen ticket")
        XCTAssertEqual(drop.workspace, ws)
        XCTAssertEqual(drop.ticket, "t_kitch01")
        XCTAssertEqual(store.pending(), [drop])
        let copy = store.folder(drop.id).appendingPathComponent(drop.files[0].file)
        XCTAssertEqual(try Data(contentsOf: copy), try Data(contentsOf: src), "metadata (Exif, place) kept byte for byte")
        XCTAssertEqual(drop.files[0].sha256, SHA256.hash(data: try Data(contentsOf: src)).map { String(format: "%02x", $0) }.joined())
        XCTAssertEqual(drop.files[0].type, "public.heic")
    }

    func testABadWorkspaceOrTicketIdIsNotKept() throws {
        let store = paired()
        let drop = try store.write(files: [], text: "x", workspace: "../etc", ticket: "PIL-12", ticketLabel: "PIL-12")
        XCTAssertNil(drop.workspace)
        XCTAssertNil(drop.ticket)
        XCTAssertNil(drop.ticketLabel)
    }

    func testHalfWrittenDropsAreNotSeenAndOldOnesAreCleared() throws {
        let store = paired()
        let half = store.root.appendingPathComponent(".tmp-abc", isDirectory: true)
        try FileManager.default.createDirectory(at: half, withIntermediateDirectories: true)
        try Data("{}".utf8).write(to: half.appendingPathComponent("drop.json"))
        XCTAssertEqual(store.pending(), [])
        store.clearUnfinished(olderThan: 3600, now: Date().addingTimeInterval(7200))
        XCTAssertFalse(FileManager.default.fileExists(atPath: half.path))
    }

    func testLimitsLeaveNothingBehind() throws {
        var store = paired()
        XCTAssertEqual(store.maxFiles, 10, "one message takes at most 10 files")
        store.maxFileBytes = 1000
        XCTAssertThrowsError(try store.write(files: [(try photo(size: 2000), "big.heic", "public.heic")], text: nil)) {
            XCTAssertEqual($0 as? SharedDropStore.Problem, .tooBig("big.heic"))
        }
        XCTAssertThrowsError(try store.write(files: [], text: "   ")) { XCTAssertEqual($0 as? SharedDropStore.Problem, .empty) }
        store.maxFiles = 1
        let two = [(try photo("a.heic", size: 10), "a.heic", "public.heic"), (try photo("b.heic", size: 10), "b.heic", "public.heic")]
        XCTAssertThrowsError(try store.write(files: two, text: nil)) { XCTAssertEqual($0 as? SharedDropStore.Problem, .tooMany) }
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: store.root.path), [".phone"])
    }

    // MARK: The app sends it to the Inbox

    @MainActor
    func testTheAppUploadsTheOriginalsAndSendsOneDropMessage() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo(), "IMG_0001.HEIC", "public.heic"), (try photo("memo.m4a", size: 99), "memo.m4a", "com.apple.m4a-audio")],
                                   text: "Kitchen left wall", workspace: ws, ticket: "t_kitch01", ticketLabel: "PIL-12 Kitchen offer")
        let relay = MockRelay(latency: .zero)
        let first = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        XCTAssertEqual(first, .init(sent: [drop.id]))
        let state = store.state(drop.id)
        XCTAssertEqual(state.blobIds.count, 2)
        XCTAssertNotNil(state.messageId)
        let calls = await relay.uploadCalls
        XCTAssertEqual(calls, 2)
        let last = await relay.requests.last
        let r = try XCTUnwrap(last)
        XCTAssertEqual(r.drop, true)
        XCTAssertEqual(r.to, ws)
        XCTAssertEqual(r.clientId, drop.id, "a retry is the same message")
        XCTAssertEqual(r.ticket, "t_kitch01")
        XCTAssertEqual(r.text, "Kitchen left wall")
        XCTAssertEqual(r.attachments?.map(\.kind), [.image, .file])
        XCTAssertEqual(r.attachments?.map(\.name), ["IMG_0001.HEIC", "memo.m4a"])
        XCTAssertNil(r.general)
        XCTAssertEqual(store.pending().map(\.id), [drop.id], "the phone keeps its copy until the workspace confirms")
        XCTAssertEqual(state.phase, .onPhone)
        let again = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        XCTAssertEqual(again, .init())
        let after = await relay.uploadCalls
        XCTAssertEqual(after, 2, "a sent drop is never uploaded twice")
        let requests = await relay.requests.count
        XCTAssertEqual(requests, 1)
    }

    @MainActor
    func testInboxOnlyHasNoTicketAndARecordedVoiceNoteGoesAsVoice() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo("Voice note.m4a", size: 50), "Voice note.m4a", "com.apple.m4a-audio")], text: "https://example.org",
                                   workspace: ws, voice: [0: 7])
        let relay = MockRelay(latency: .zero)
        _ = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        let last = await relay.requests.last
        let r = try XCTUnwrap(last)
        XCTAssertNil(r.ticket)
        XCTAssertEqual(r.drop, true)
        XCTAssertEqual(r.attachments?.first?.kind, .voice)
        XCTAssertEqual(r.attachments?.first?.duration, 7)
        XCTAssertEqual(drop.files.first?.kind, "voice")
    }

    // ORCH-7056 (issue 7730): a voice note of a share or the Inbox carries its words

    @MainActor
    func testAVoiceNoteOfADropCarriesItsWords() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo("Voice note.m4a", size: 50), "Voice note.m4a", "com.apple.m4a-audio"), (try photo(), "IMG_0001.HEIC", "public.heic")],
                                   text: "For the kitchen", workspace: ws, voice: [0: 7])
        let relay = MockRelay(latency: .zero)
        let cutOff = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], words: { _ in .later })
        XCTAssertEqual(cutOff, .init(waiting: [drop.id]), "cut off in the background: it waits, it does not go without its words")
        let sent = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], words: { _ in .note(.init(text: "Call Meier tomorrow.", spoken: true)) })
        XCTAssertEqual(sent, .init(sent: [drop.id]))
        let last = await relay.requests.last
        let r = try XCTUnwrap(last)
        XCTAssertEqual(r.text, "For the kitchen\n\nVoice note: Call Meier tomorrow.\n\n(Voice transcript: some words may be misheard.)")
        XCTAssertEqual(r.attachments?.map(\.kind), [.voice, .image], "the recording goes with it")
    }

    @MainActor
    func testLongWordsOfADropGoWholeInATextFile() async throws {
        let store = paired()
        let long = (0..<5000).map { "word\($0)" }.joined(separator: " ")
        let drop = try store.write(files: [(try photo("New Recording 4.m4a", size: 50), "New Recording 4.m4a", "com.apple.m4a-audio")], text: nil, workspace: ws)
        let relay = MockRelay(latency: .zero)
        _ = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], words: { _ in .note(.init(text: long, spoken: true)) })
        let last = await relay.requests.last
        let r = try XCTUnwrap(last), text = try XCTUnwrap(r.text)
        XCTAssertTrue(text.hasPrefix("Recording New Recording 4.m4a: word0 word1 ")); XCTAssertLessThan(text.count, 600)
        XCTAssertTrue(text.contains("all the words are in Voice note words.txt")); XCTAssertTrue(text.hasSuffix(DropWords.line))
        XCTAssertEqual(r.attachments?.map(\.name), ["New Recording 4.m4a", "Voice note words.txt"])
        let blob = try XCTUnwrap(store.state(drop.id).blobIds[DropWords.localFile])
        XCTAssertEqual(r.attachments?.last?.blobId, blob)
        let kept = try String(contentsOf: store.folder(drop.id).appendingPathComponent(DropWords.localFile), encoding: .utf8)
        XCTAssertTrue(kept.contains(long) && kept.hasSuffix(DropWords.line), "every word is in the file")
    }

    func testANoteWithoutWordsSaysWhyAndAnOldStateIsStillRead() throws {
        let drop = SharedDrop(id: "d", phone: "ph_1", createdAt: "2027-01-02T10:00:00Z", text: nil,
                              files: [.init(file: "1-a.m4a", name: "a.m4a", type: "public.mpeg-4-audio", size: 1, sha256: "x", kind: "voice")])
        var s = SharedDropState(); s.words = ["1-a.m4a": DropWords.failed]
        XCTAssertEqual(DropWords.compose(drop, s).text, "Voice note: (This could not be written down. Listen to the file.)")
        XCTAssertNil(DropWords.compose(drop, SharedDropState()).text)
        XCTAssertNil(try JSONDecoder().decode(SharedDropState.self, from: Data(#"{"blobIds":{},"badTries":0}"#.utf8)).words)
    }

    func testLongWordsWithNoRoomForAFileAreMarkedWhereTheyEnd() {
        let files = (1...10).map { SharedDrop.File(file: "\($0)-a.m4a", name: "a.m4a", type: "public.mpeg-4-audio", size: 1, sha256: "x", kind: $0 == 1 ? "voice" : nil) }
        let drop = SharedDrop(id: "d", phone: "ph_1", createdAt: "2027-01-02T10:00:00Z", text: nil, files: files)
        var s = SharedDropState(); s.words = ["1-a.m4a": .init(text: String(repeating: "word ", count: 6000), spoken: true)]
        let c = DropWords.compose(drop, s)
        XCTAssertNil(c.whole); XCTAssertLessThanOrEqual(c.text?.count ?? 0, 20000)
        XCTAssertTrue(c.text?.hasSuffix("[part missing]\n\n" + DropWords.line) == true)
    }

    func testASpokenCommentThatIsTooLongSaysSo() {
        XCTAssertFalse(PinWords.fit("short").cut)
        let fit = PinWords.fit(String(repeating: "word ", count: 900))
        XCTAssertTrue(fit.cut); XCTAssertTrue(fit.text.hasSuffix("word [part missing]")); XCTAssertLessThanOrEqual(fit.text.count, 2000)
    }

    @MainActor
    func testADropForAWorkspaceThatIsGoneNeverGoesToAnother() async throws {
        let store = paired()
        let gone = try store.write(files: [], text: "a note", workspace: "ws_gone000001", ticket: "t_kitch01", ticketLabel: "PIL-12")
        let relay = MockRelay(latency: .zero)
        _ = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        let sent = await relay.requests.count
        XCTAssertEqual(sent, 0, "never to another workspace than the one picked")
        XCTAssertEqual(store.state(gone.id).phase, .couldNotSend)
        XCTAssertNil(SharedDropSender.target(SharedDrop(id: "x", phone: "ph_1", createdAt: "", text: nil, files: [], ticket: "t_kitch01"), [ws]))
        XCTAssertEqual(SharedDropSender.target(SharedDrop(id: "x", phone: "ph_1", createdAt: "", text: nil, files: []), [ws]), ws)
    }

    @MainActor
    func testTheWorkspacesAckConfirmsItAndThePhonesCopyGoes() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo(), "IMG_0001.HEIC", "public.heic")], text: nil, workspace: ws)
        let relay = MockRelay(latency: .zero)
        _ = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        let mid = try XCTUnwrap(store.state(drop.id).messageId)
        XCTAssertEqual(SharedDropSender.confirm(store) { _ in nil }, [], "no ack yet: it stays On this phone")
        XCTAssertEqual(SharedDropSender.confirm(store) { $0 == mid ? "In the Inbox: 1 item" : nil }, [drop.id])
        let state = store.state(drop.id)
        XCTAssertEqual(state.phase, .inWorkspace)
        XCTAssertEqual(state.phase.words, "In the workspace")
        XCTAssertEqual(state.answer, "In the Inbox: 1 item")
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: store.folder(drop.id).path).sorted(), ["drop.json", "state.json"])
        XCTAssertEqual(store.pending(), [])
        XCTAssertEqual(store.all().map(\.id), [drop.id], "kept as a line for the phone's lists")
        XCTAssertEqual(SharedDropSender.messageIds(store), [mid])
    }

    @MainActor
    func testTheMockWorkspaceAcksADropQuietly() async throws {
        let relay = MockRelay(latency: .zero)
        var r = SendRequest(to: ws, clientId: UUID().uuidString.lowercased(), text: "a note")
        r.drop = true
        let receipt = try await relay.send(r)
        let messages = try await relay.messages(after: nil, limit: nil).items
        let mine = try XCTUnwrap(messages.first { $0.id == receipt.id })
        XCTAssertTrue(mine.message.body.isSilentResult, "a share is never a chat bubble or a new topic")
        let ack = try XCTUnwrap(messages.first { $0.message.replyTo == receipt.id })
        XCTAssertEqual(ack.message.body.update?.kind, "ack")
        XCTAssertEqual(ack.message.body.text, "In the Inbox: 1 item")
    }

    @MainActor
    func testAFailedUploadWaitsForTheNextStart() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo("a.heic"), "a.heic", "public.heic"), (try photo("b.heic"), "b.heic", "public.heic")], text: nil,
                                   workspace: ws)
        let relay = MockRelay(latency: .zero)
        await relay.queueUploadFailures([503])   // the relay is busy once
        let first = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        XCTAssertEqual(first, .init(waiting: [drop.id]))
        XCTAssertEqual(store.state(drop.id), SharedDropState(), "nothing marked sent, nothing counted against it")
        let second = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws])
        XCTAssertEqual(second, .init(sent: [drop.id]))
        XCTAssertEqual(store.state(drop.id).blobIds.count, 2)
    }

    @MainActor
    func testAnUploadWithAnotherHashIsCountedAndEndsAsCouldNotSend() async throws {
        let store = paired()
        let drop = try store.write(files: [(try photo(), "a.heic", "public.heic")], text: nil, workspace: ws)
        let relay = MockRelay(latency: .zero)
        let broken: SharedDropSender.Upload = { _, f, _ in BlobUpload(blobId: "b_0000000000000001", size: f.size, sha256: "00") }
        for _ in 0..<SharedDropState.maxBadTries {
            let r = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], upload: broken)
            XCTAssertEqual(r, .init(waiting: [drop.id]))
        }
        XCTAssertEqual(store.state(drop.id).phase, .couldNotSend)
        XCTAssertEqual(store.state(drop.id).phase.words, "Could not send")
        let r = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], upload: broken)
        XCTAssertEqual(r, .init(), "it stops trying")
        // forgotten after the keep time, like a confirmed one
        store.forgetOld(now: Date().addingTimeInterval(Double(SharedDropStore.keepDays + 1) * 86400))
        XCTAssertEqual(store.all(), [])
    }

    @MainActor
    func testFilesTheExtensionUploadedAreTakenAndItsUploadIsWaitedFor() async throws {
        let store = paired()
        let a = try photo("a.heic")
        let drop = try store.write(files: [(a, "a.heic", "public.heic")], text: nil, workspace: ws, extensionUpload: true)
        XCTAssertEqual(drop.extensionUpload, true)
        let relay = MockRelay(latency: .zero)
        let counter = Counter()
        let counting: SharedDropSender.Upload = { _, _, _ in await counter.add(); return nil }
        let first = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], upload: counting)
        XCTAssertEqual(first, .init(waiting: [drop.id]))
        let started = await counter.n
        XCTAssertEqual(started, 0, "the extension's own upload is still going: the app does not start a second one")
        // the extension saw it finish while it ran
        let up = try await relay.uploadBlob(file: store.folder(drop.id).appendingPathComponent(drop.files[0].file), contentType: "image/heic")
        store.saveExtensionUpload(SharedUpload(blobId: up.blobId, size: up.size, sha256: up.sha256), drop: drop.id, file: drop.files[0].file)
        let second = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], upload: counting)
        XCTAssertEqual(second, .init(sent: [drop.id]))
        XCTAssertEqual(store.state(drop.id).blobIds[drop.files[0].file], up.blobId)
        // after the wait the app uploads by itself
        let late = try store.write(files: [(try photo("b.heic"), "b.heic", "public.heic")], text: nil,
                                   now: Date().addingTimeInterval(-SharedDropStore.extensionWait - 60), workspace: ws, extensionUpload: true)
        _ = await SharedDropSender.send(store, as: "ph_1", using: relay, workspaces: [ws], upload: counting)
        let then = await counter.n
        XCTAssertEqual(then, 1, "\(late.id) goes up from the app")
    }

    @MainActor
    func testABackgroundUploadsAnswerIsRecorded() throws {
        #if canImport(UIKit)
        let store = paired()
        let drop = try store.write(files: [(try photo(), "a.heic", "public.heic")], text: nil, workspace: ws)
        let f = drop.files[0]
        BackgroundDropUploads.record(drop: drop.id, file: f.file, upload: SharedUpload(blobId: "b_0000000000000009", size: f.size, sha256: "00"),
                                     refused: false, store: store)
        XCTAssertEqual(store.state(drop.id).badTries, 1, "another hash is counted, never kept")
        BackgroundDropUploads.record(drop: drop.id, file: f.file, upload: nil, refused: false, store: store)
        XCTAssertEqual(store.state(drop.id).badTries, 1, "offline is not counted")
        BackgroundDropUploads.record(drop: drop.id, file: f.file, upload: SharedUpload(blobId: "b_0000000000000009", size: f.size, sha256: f.sha256),
                                     refused: false, store: store)
        XCTAssertEqual(store.state(drop.id).blobIds[f.file], "b_0000000000000009")
        #endif
    }

    func testTheRelaysAnswerToAnUploadIsRead() {
        let ok = ShareSessions.answer(status: 201, body: Data(#"{"blob_id":"b_0000000000000001","size":5,"sha256":"ab"}"#.utf8), failed: false)
        XCTAssertEqual(ok.upload, SharedUpload(blobId: "b_0000000000000001", size: 5, sha256: "ab"))
        XCTAssertTrue(ShareSessions.answer(status: 413, body: Data(), failed: false).refused)
        XCTAssertFalse(ShareSessions.answer(status: 429, body: Data(), failed: false).refused)
        XCTAssertFalse(ShareSessions.answer(status: 401, body: Data(), failed: false).refused, "a sign-in problem waits, never ends a share")
        XCTAssertFalse(ShareSessions.answer(status: 403, body: Data(), failed: false).refused)
        XCTAssertTrue(ShareSessions.isOurs(ShareSessions.share("abc")))
        XCTAssertTrue(ShareSessions.isOurs(ShareSessions.app))
        XCTAssertFalse(ShareSessions.isOurs("io.severin.other"))
        XCTAssertFalse(ShareSessions.answer(status: 0, body: Data(), failed: true).refused)
        XCTAssertEqual(ShareSessions.parts("abc/1-a.heic")?.file, "1-a.heic")
        XCTAssertNil(ShareSessions.parts("nothing"))
    }

    func testTheUploadPassGoesOnlyToASafeRelay() throws {
        let pass = ShareUploadPass(relay: URL(string: "https://relay.example.org")!, phoneId: "ph_1", token: "t")
        let req = try XCTUnwrap(pass.uploadRequest(mime: "image/heic", version: "2.0.0"))
        XCTAssertEqual(req.url?.absoluteString, "https://relay.example.org/v1/phone/blobs")
        XCTAssertEqual(req.value(forHTTPHeaderField: "X-Orch-Phone"), "ph_1")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Content-Type"), "image/heic")
        XCTAssertNil(ShareUploadPass(relay: URL(string: "http://relay.example.org")!, phoneId: "ph_1", token: "t").uploadRequest(mime: "a/b", version: nil))
    }

    @MainActor
    func testNothingIsSavedWhileSignedOutAndNothingGoesUpUnderAnotherPairing() async throws {
        let store = paired()
        let mine = try store.write(files: [], text: "a note", workspace: ws)
        store.setPairedPhone(nil)
        XCTAssertThrowsError(try store.write(files: [], text: "x")) { XCTAssertEqual($0 as? SharedDropStore.Problem, .notPaired) }
        store.setPairedPhone("ph_2")
        let relay = MockRelay(latency: .zero)
        let r = await SharedDropSender.send(store, as: "ph_2", using: relay, workspaces: [ws])
        XCTAssertEqual(r, .init())
        XCTAssertFalse(store.pending().contains(mine), "a drop of the old pairing is deleted, never sent")
        let moved = try photo("m.heic")
        _ = try store.write(files: [(moved, "m.heic", "public.heic")], text: nil, moving: true)
        XCTAssertFalse(FileManager.default.fileExists(atPath: moved.path), "the extension's own temporary copy is moved")
        store.removeAll()
        XCTAssertEqual(store.pending(), [])
        XCTAssertNil(store.pairedPhone())
    }

    func testTheShareSheetsListsBelongToThePairedPhone() {
        let store = paired()
        let c = ShareContext(phone: "ph_1", workspaces: [.init(id: ws, name: "Pilatus", tickets: [.init(id: "t_kitch01", key: "PIL-12", title: "Kitchen offer")],
                                                              lastOpen: "t_kitch01")])
        store.setContext(c)
        XCTAssertEqual(store.context(), c)
        XCTAssertEqual(c.workspaces[0].tickets[0].label, "PIL-12 Kitchen offer")
        store.setPairedPhone("ph_2")
        XCTAssertNil(store.context(), "another pairing never sees the old lists")
        store.setLastWorkspace(ws)
        XCTAssertEqual(store.lastWorkspace(), ws)
    }

    func testMimeTypes() {
        XCTAssertEqual(SharedDropSender.mime("public.jpeg"), "image/jpeg")
        XCTAssertEqual(SharedDropSender.mime("com.adobe.pdf"), "application/pdf")
        XCTAssertEqual(SharedDropSender.mime("org.openxmlformats.wordprocessingml.document"),
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        XCTAssertEqual(SharedDropSender.mime("not.a.type"), "application/octet-stream")
    }

    // MARK: The message

    func testADropRequestTakesOnlyItsOwnFields() throws {
        var r = SendRequest(to: ws, clientId: UUID().uuidString.lowercased(), text: "x", ticket: "t_kitch01")
        r.drop = true
        XCTAssertNoThrow(try r.validate())
        let changes: [(inout SendRequest) -> Void] = [{ $0.general = true; $0.ticket = nil }, { $0.location = LocationShare(lat: 47, lon: 8) },
                                                      { $0.replyTo = "m_abc" }, { $0.humanReview = true }, { $0.ticket = "PIL-12" }]
        for change in changes {
            var bad = r
            change(&bad)
            XCTAssertThrowsError(try bad.validate()) { XCTAssertEqual($0 as? SendRequest.Problem, .badDrop) }
        }
    }

    func testADropTextIsNeverABubble() throws {
        let b = try JSONCoding.decoder.decode(TextBody.self, from: Data(#"{"text":"a note","drop":true}"#.utf8))
        XCTAssertTrue(b.isDrop)
        XCTAssertTrue(b.isSilentResult)
        let again = try JSONCoding.decoder.decode(TextBody.self, from: try JSONCoding.encoder.encode(b))
        XCTAssertTrue(again.isDrop)
    }

    // MARK: The share sheet's words

    func testTheSheetsWords() {
        XCTAssertEqual(ShareSheetRules.summary([.photo, .photo, .photo]), "3 photos")
        XCTAssertEqual(ShareSheetRules.summary([.voice]), "1 voice memo")
        XCTAssertEqual(ShareSheetRules.summary([.pdf, .text]), "1 PDF and a note")
        XCTAssertEqual(ShareSheetRules.summary([.photo, .video]), "2 items")
        XCTAssertEqual(ShareSheetRules.summary([.link]), "A link")
        XCTAssertEqual(ShareSheetRules.sendTitle(.inbox), "Send to Inbox")
        XCTAssertEqual(ShareSheetRules.sendTitle(.ticket(id: "t_kitch01", label: "ORCH-412 Kitchen offer Meier")), "Send to ORCH-412 Kitchen offer Meier")
        XCTAssertEqual(ShareSheetRules.footer(.ticket(id: "t_kitch01", label: "x"), kinds: [.photo, .photo, .photo]),
                       "Goes on the ticket as one note with 3 photos.")
        XCTAssertEqual(ShareSheetRules.initialTarget(picked: nil), .inbox, "Inbox only is the default")
        XCTAssertEqual(ShareSheetRules.initialWorkspace(["ws_a", "ws_b"], last: "ws_b"), "ws_b")
        XCTAssertEqual(ShareSheetRules.initialWorkspace(["ws_a"], last: "ws_gone"), "ws_a")
        XCTAssertEqual(ShareSheetRules.clock(67), "1:07")
        XCTAssertTrue(ShareSheetRules.voiceFits(files: 9, most: 10))
        XCTAssertFalse(ShareSheetRules.voiceFits(files: 10, most: 10), "a voice note with ten files was dropped without a word (ORCH-5267)")
        XCTAssertEqual(ShareSheetRules.voiceFull(most: 10), "10 files is the most: type a line")
        let rows = [ShareContext.TicketRow(id: "t_1aaaaa", key: "PIL-12", title: "Kitchen offer"), .init(id: "t_2aaaaa", key: "PIL-13", title: "Roof")]
        XCTAssertEqual(ShareSheetRules.search(rows, "kitch").map(\.id), ["t_1aaaaa"])
        XCTAssertEqual(ShareSheetRules.search(rows, "pil-13").map(\.id), ["t_2aaaaa"])
        XCTAssertEqual(ShareSheetRules.search(rows, " ").count, 2)
    }

    func testTheMetaLineSaysTimePlaceAndCamera() throws {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = try XCTUnwrap(TimeZone(identifier: "Europe/Zurich"))
        let now = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 17, hour: 15)))
        let today = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 17, hour: 14, minute: 2)))
        XCTAssertEqual(ShareSheetRules.metaLine(taken: today, place: "Zürich", camera: "iPhone 17", now: now, calendar: cal),
                       "Taken today 14:02 · Zürich · iPhone 17")
        let older = try XCTUnwrap(cal.date(from: DateComponents(year: 2026, month: 12, day: 9, hour: 9, minute: 5)))
        XCTAssertEqual(ShareSheetRules.metaLine(taken: older, place: nil, camera: nil, now: now, calendar: cal), "Taken 9 Dec 09:05")
        XCTAssertNil(ShareSheetRules.metaLine(taken: nil, place: " ", camera: nil, now: now, calendar: cal))
    }

    // MARK: The built app (CI): the extension is inside it, and the app group folder exists in the ad hoc build.

    func testTheAppCarriesTheShareExtension() throws {
        let appex = try XCTUnwrap(Bundle.main.builtInPlugInsURL).appendingPathComponent("OrchShare.appex")
        let bundle = try XCTUnwrap(Bundle(url: appex), "OrchShare.appex is embedded in the app")
        let info = try XCTUnwrap(bundle.infoDictionary)
        let ext = try XCTUnwrap(info["NSExtension"] as? [String: Any])
        XCTAssertEqual(ext["NSExtensionPointIdentifier"] as? String, "com.apple.share-services")
        XCTAssertEqual(info["CFBundleShortVersionString"] as? String, Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
        XCTAssertNotNil(info["NSMicrophoneUsageDescription"], "the voice note asks for the microphone with a reason")
        XCTAssertNotNil(bundle.url(forResource: "PrivacyInfo", withExtension: "xcprivacy"), "the extension has its privacy manifest")
        XCTAssertNotNil(Bundle.main.url(forResource: "PrivacyInfo", withExtension: "xcprivacy"), "the app has its privacy manifest")
        let rule = try XCTUnwrap((ext["NSExtensionAttributes"] as? [String: Any])?["NSExtensionActivationRule"] as? [String: Any])
        XCTAssertEqual(rule["NSExtensionActivationSupportsImageWithMaxCount"] as? Int, 10)
    }

    func testTheNotificationExtensionCarriesTheAppsVersion() throws {
        let appex = try XCTUnwrap(Bundle.main.builtInPlugInsURL).appendingPathComponent("OrchNotify.appex")
        let info = try XCTUnwrap(Bundle(url: appex)?.infoDictionary)
        XCTAssertEqual(info["CFBundleShortVersionString"] as? String, Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String)
        XCTAssertEqual(info["CFBundleVersion"] as? String, Bundle.main.infoDictionary?["CFBundleVersion"] as? String)
    }

    func testTheAppGroupFolderIsThereAndSharedWithTheExtension() throws {
        let store = try XCTUnwrap(SharedDropStore.shared(), "the app group entitlement reached the built app")
        let before = store.pairedPhone()
        store.setPairedPhone(before ?? "ph_test")
        defer { store.setPairedPhone(before) }
        // What the extension writes there, the app reads: same folder, same code (SharedDrops.swift is in both).
        let drop = try store.write(files: [(try photo(), "IMG_0001.HEIC", "public.heic")], text: nil)
        defer { store.remove(drop.id) }
        XCTAssertTrue(store.pending().contains(drop))
    }
}

private actor Counter {
    var n = 0
    func add() { n += 1 }
}
