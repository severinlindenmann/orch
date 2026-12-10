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
        model.openSampleInvite(); await model.connect(phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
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
}
