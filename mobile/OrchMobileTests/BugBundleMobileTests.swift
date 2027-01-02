import XCTest
@testable import OrchMobile

/// Bug bundle (mobile), bug hunt 10 Dec: one test per fix, the ticket key in the test name.
@MainActor
final class BugBundleMobileTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("bug-bundle-\(UUID().uuidString)")
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
    }
    override func tearDown() {
        PhoneKey.store = savedKeyStore
        try? FileManager.default.removeItem(at: dir)
    }

    private func ready(pendingSignOut: PendingSignOut.Store? = nil) async -> AppModel {
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir.appendingPathComponent("outbox"),
                             pendingSignOut: pendingSignOut)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        return model
    }

    // MARK: ORCH-3694 a typed answer after a refused one

    func testORCH3694ANewAnswerAfterARefusalIsSentWithANewClientId() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let q = try XCTUnwrap(model.questions.first { !$0.isAllow && $0.message.body.options.count >= 2 })
        let (a, b) = (q.message.body.options[0], q.message.body.options[1])
        await mock.queueAnswerFailures([422])
        await model.answer(q, with: a)
        let refused = try XCTUnwrap(model.outbox.items.first { $0.questionMessageId == q.id })
        XCTAssertNotNil(refused.failure, "the first answer was refused")

        await model.answer(q, with: b)   // typed in the composer / Make ticket / review bar Accept
        XCTAssertEqual(model.answers[q.id], b, "the new words were sent")
        let sent = await mock.answerRequests
        XCTAssertEqual(sent.count, 2)
        XCTAssertEqual(sent.last?.answer, b)
        XCTAssertNotEqual(sent.last?.clientId, refused.clientId, "a new client_id, not the refused one")
        XCTAssertFalse(model.outbox.items.contains { $0.clientId == refused.clientId }, "the refused copy is gone")
    }

    func testORCH3694AnAnswerTheRelayMayHoldIsNeverReplaced() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let q = try XCTUnwrap(model.questions.first { !$0.isAllow && $0.message.body.options.count >= 2 })
        await mock.setLoseNextAnswerReply()   // stored, the reply is lost: the relay may hold this body
        await model.answer(q, with: q.message.body.options[0])
        let first = try XCTUnwrap(model.outbox.items.first { $0.questionMessageId == q.id })
        XCTAssertEqual(first.mayBeStored, true)
        let again = model.outbox.enqueueAnswer(question: q, answer: q.message.body.options[1])
        XCTAssertEqual(again.clientId, first.clientId, "still one answer per question: the same item")
        XCTAssertEqual(again.answer, q.message.body.options[0])
    }

    // MARK: ORCH-3695 sign out while offline

    func testORCH3695AnOfflineSignOutIsSentAgainLater() async throws {
        let pending = PendingSignOut.Store.memory()
        let model = await ready(pendingSignOut: pending)
        let mock = try XCTUnwrap(model.mock)
        let creds = try XCTUnwrap(model.credentials)
        await mock.setOffline(true)
        await model.signOut()
        XCTAssertEqual(model.phase, .onboarding, "signed out on this phone at once")
        XCTAssertEqual(pending.load(), creds, "the relay has not heard it: kept to send again")
        let heardWhileOffline = await mock.isSignedOut
        XCTAssertFalse(heardWhileOffline)

        await model.finishPendingSignOut()   // still offline: kept
        XCTAssertNotNil(pending.load())

        await mock.setOffline(false)
        await model.finishPendingSignOut()   // the app is active again with a network
        let heard = await mock.isSignedOut
        XCTAssertTrue(heard, "the relay revoked the phone")
        XCTAssertNil(pending.load(), "nothing kept once the relay took it")
    }

    func testORCH3695AnOnlineSignOutKeepsNothingAndAGoneSignInEndsIt() async throws {
        let pending = PendingSignOut.Store.memory()
        let model = await ready(pendingSignOut: pending)
        await model.signOut()
        XCTAssertNil(pending.load())
        XCTAssertTrue(PendingSignOut.shouldRetry(URLError(.notConnectedToInternet)))
        XCTAssertTrue(PendingSignOut.shouldRetry(RelayError.network("x")))
        XCTAssertTrue(PendingSignOut.shouldRetry(RelayError.api(status: 503, code: "e", message: "")))
        XCTAssertFalse(PendingSignOut.shouldRetry(RelayError.unauthorized), "401: the sign-in is gone already")
        XCTAssertFalse(PendingSignOut.shouldRetry(RelayError.api(status: 403, code: "e", message: "")))
    }

    // MARK: ORCH-3697 a locked key never sends unsigned

    private func textItem(_ box: Outbox) throws -> OutboxItem {
        try box.enqueue(MessageDraft(text: "hello"), to: .general(workspace: MockRelay.pilatus))
    }

    func testORCH3697ALockedKeyKeepsTheSendQueued() async throws {
        PhoneKey.store = PhoneKey.Store(load: { nil }, save: { _ in true }, delete: {}, unreadable: { true })
        let box = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_iphone0001")
        let mock = MockRelay(latency: .zero)
        let item = try textItem(box)
        let events = await box.flush(using: mock)
        XCTAssertTrue(events.isEmpty, "not failed, not offline: it waits")
        let now = try XCTUnwrap(box.item(clientId: item.clientId))
        XCTAssertTrue(now.isWaiting, "still queued")
        XCTAssertNil(now.failure)
        let sent = await mock.requests
        XCTAssertTrue(sent.isEmpty, "never sent unsigned")
        XCTAssertThrowsError(try PhoneKey.forSigning()) { XCTAssertEqual($0 as? PhoneKey.Locked, PhoneKey.Locked()) }

        PhoneKey.store = .memory(); _ = try PhoneKey.makeNew()   // unlocked again: the key is readable
        _ = await box.flush(using: mock)
        let after = await mock.requests
        XCTAssertEqual(after.count, 1)
        XCTAssertNotNil(after.first?.envelope, "the envelope comes back once the key is readable")
    }

    func testORCH3697APhoneWithoutAKeyStillSendsUnsigned() async throws {
        PhoneKey.store = PhoneKey.Store(load: { nil }, save: { _ in true }, delete: {})
        XCTAssertNil(try PhoneKey.forSigning(), "no key at all (paired before keys): not an error")
        let box = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_iphone0001")
        let mock = MockRelay(latency: .zero)
        _ = try textItem(box)
        _ = await box.flush(using: mock)
        let sent = await mock.requests
        XCTAssertEqual(sent.count, 1)
        XCTAssertNil(sent.first?.envelope)
        XCTAssertTrue(AppModel.isRetryable(PhoneKey.Locked()))
        XCTAssertEqual(AppModel.v2Problem(PhoneKey.Locked(), workspace: "W"), "Unlock your iPhone, then try again.")
    }

    // MARK: ORCH-3698 bundle

    private func voiceDraft(_ name: String) throws -> MessageDraft {
        let f = dir.appendingPathComponent(name)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try Data(repeating: 1, count: 64).write(to: f)
        return MessageDraft(voice: DraftVoice(url: f, duration: 3, transcript: "more", lang: "en", langSource: .detected))
    }

    func testORCH3698_1DiscardingTheFirstTakeDropsItsExtraTakes() throws {
        let box = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_a")
        let first = try box.enqueue(voiceDraft("a.m4a"), to: .newTopic(workspace: "ws_abcdefghij"))
        let take = try box.enqueue(voiceDraft("b.m4a"), to: .newTopic(workspace: "ws_abcdefghij"), joinAfter: first.clientId)
        let other = try box.enqueue(voiceDraft("c.m4a"), to: .newTopic(workspace: "ws_abcdefghij"), joinAfter: "another-first")
        box.discard(first.clientId)
        XCTAssertNil(box.item(clientId: take.clientId), "its topic will never exist: the take goes too")
        XCTAssertFalse(FileManager.default.fileExists(atPath: box.folder(take.clientId).path), "with its audio")
        XCTAssertNotNil(box.item(clientId: other.clientId), "another topic's take stays")
    }

    func testORCH3698_2AStreamThatStayedOpenDoesNotCountAsAFailure() {
        XCTAssertEqual(AppModel.liveFailures(4, cleanEndAfter: 45), 0, "a proxy closing an idle line after a while")
        XCTAssertEqual(AppModel.liveFailures(4, cleanEndAfter: 0.5), 5, "a stream that ends at once still counts")
        var n = 0
        for _ in 0..<20 { n = AppModel.liveFailures(n, cleanEndAfter: 60) }
        XCTAssertLessThan(n, 5, "many quiet reconnects never stop the live feed")
    }

    func testORCH3698_3NoConnectionIsSeenAsTheRealClientSaysIt() {
        XCTAssertTrue(AppModel.isNoConnection(RelayError.network("Could not reach your workspace server. Check your connection.")))
        XCTAssertTrue(AppModel.isNoConnection(URLError(.notConnectedToInternet)))
        XCTAssertFalse(AppModel.isNoConnection(RelayError.api(status: 404, code: "not_found", message: "")))
        XCTAssertFalse(AppModel.isNoConnection(RelayError.unauthorized))
    }

    func testORCH3698_4SnapshotAndOutboxStayOutOfTheBackup() throws {
        let outboxDir = dir.appendingPathComponent("outbox")
        _ = Outbox(directory: outboxDir, phone: "ph_a")
        XCTAssertEqual(try outboxDir.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)

        let url = LocalSnapshotStore.url(besideOutbox: outboxDir)
        let snapshot = LocalSnapshot(phoneId: "ph_a", savedAt: Date(), workspaces: [], questions: [], questionLog: [:], messages: [],
                                     updates: [], answers: [:], messagesNext: nil)
        LocalSnapshotStore.save(snapshot, to: url)
        LocalSnapshotStore.flush(at: url)
        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
        XCTAssertEqual(try url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    func testORCH3698_5AddKeepsOneClientIdUntilTheRelayTookIt() async throws {
        let model = await ready()
        let mock = try XCTUnwrap(model.mock)
        let reports = try XCTUnwrap(model.workspaces.first { $0.id == MockRelay.reports })
        let ws = MockRelay.pilatus, t = "t_7k3f9q"
        let id = model.teamAddClientId(workspace: ws, ticket: t, add: reports.id)
        XCTAssertEqual(model.teamAddClientId(workspace: ws, ticket: t, add: reports.id), id, "a tap again is the same Add")

        await mock.queueSendFailures([503])   // relay busy: the Add is tried again with the same id
        _ = await model.addToTicketChat(workspace: ws, ticket: t, add: reports, waitTries: 1)
        _ = await model.addToTicketChat(workspace: ws, ticket: t, add: reports, waitTries: 1)
        let sent = await mock.requests
        XCTAssertEqual(sent.last?.clientId, id)
        XCTAssertNotEqual(model.teamAddClientId(workspace: ws, ticket: t, add: reports.id), id, "taken: a later Add is a new ask")
    }

    func testORCH3698_6ADroppedDictationLeavesNoTempAudio() {
        let tmp = URL(fileURLWithPath: "/tmp/orch-voice-x.m4a")
        XCTAssertEqual(VoiceInput.leftoverAudio(mode: .live, recording: true, file: tmp), tmp)
        XCTAssertNil(VoiceInput.leftoverAudio(mode: .live, recording: false, file: tmp), "being written down: finish deletes it")
        XCTAssertNil(VoiceInput.leftoverAudio(mode: .file(tmp), recording: true, file: tmp), "a file standing in for the mic stays")
    }

    func testORCH3698_7ThePlayedListKeepsTheNewest() {
        var list: [String] = []
        for i in 0..<2100 { list = SpeechPlayer.keepNewest(list, adding: "m\(i)") }
        XCTAssertEqual(list.count, 2000)
        XCTAssertEqual(list.first, "m100")
        XCTAssertEqual(list.last, "m2099")
        list = SpeechPlayer.keepNewest(list, adding: "m100")
        XCTAssertEqual(list.count, 2000)
        XCTAssertEqual(list.last, "m100", "played again: newest")
    }
}
