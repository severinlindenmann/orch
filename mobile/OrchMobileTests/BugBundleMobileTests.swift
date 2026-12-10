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

    private func ready() async -> AppModel {
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir.appendingPathComponent("outbox"))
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
}
