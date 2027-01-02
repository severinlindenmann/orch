import XCTest
@testable import OrchMobile

/// ORCH-3434: an answer shows at once and is checked in the back: Sending -> Sent -> Accepted, Not sent -> Try again / Discard,
/// with a haptic for the tap, the receipt and a refusal.
@MainActor
final class AnswerStatusTests: XCTestCase {
    private func item(failure: String? = nil, sent: String? = nil) -> OutboxItem {
        var o = OutboxItem(clientId: "c_1", phone: "ph_1", kind: .answer, workspace: "ws_a", createdAt: "2026-12-08T10:00:00Z", ticket: "t_x")
        o.questionMessageId = "m_qx"; o.answer = "DATE"; o.failure = failure; o.sentMessageId = sent
        return o
    }

    func testStatusFollowsTheAnswerFromTapToAccepted() {
        typealias R = AnswerStatusRules
        XCTAssertNil(R.status(pending: false, sending: false, outbox: nil, answered: false, sentAt: nil, workspaceActedSince: false), "open card")
        XCTAssertEqual(R.status(pending: true, sending: false, outbox: nil, answered: false, sentAt: nil, workspaceActedSince: false), .undo)
        XCTAssertEqual(R.status(pending: true, sending: true, outbox: item(), answered: false, sentAt: nil, workspaceActedSince: false), .sending)
        XCTAssertEqual(R.status(pending: false, sending: false, outbox: item(), answered: false, sentAt: nil, workspaceActedSince: false), .waiting,
                       "offline: it waits on the phone")
        XCTAssertEqual(R.status(pending: false, sending: false, outbox: item(failure: "Question not found."), answered: false, sentAt: nil,
                                workspaceActedSince: false), .failed(clientId: "c_1"), "refused: Not sent, never Waiting to send for good")
        XCTAssertEqual(R.status(pending: false, sending: false, outbox: nil, answered: true, sentAt: Date(), workspaceActedSince: false), .sent)
        XCTAssertEqual(R.status(pending: false, sending: false, outbox: nil, answered: true, sentAt: Date(), workspaceActedSince: true), .accepted)
        XCTAssertNil(R.status(pending: false, sending: false, outbox: nil, answered: true, sentAt: nil, workspaceActedSince: false),
                     "answered before a restart or elsewhere: no claim about delivery")
        XCTAssertEqual(AnswerStatus.sent.text, "Sent"); XCTAssertEqual(AnswerStatus.accepted.text, "Accepted")
        XCTAssertEqual(AnswerStatus.failed(clientId: "c").text, "Not sent"); XCTAssertNil(AnswerStatus.undo.text)
    }

    func testAcceptedNeedsTheWorkspaceToWriteInThatChatAfterTheAnswer() {
        let sent = AnswerStatusRules.date("2026-12-08T10:00:00Z")!
        func text(_ id: String, from: String, ticket: String?, at: String) -> PhoneMessage {
            PhoneMessage(message: TextMessage(id: id, from: from, to: from == "ph_1" ? "ws_a" : "ph_1", type: "text", createdAt: at,
                                              ticket: ticket, body: TextBody(text: "x")), workspaceName: "A")
        }
        let older = text("m_old", from: "ws_a", ticket: "t_x", at: "2026-12-08T09:59:00Z")
        let otherChat = text("m_other", from: "ws_a", ticket: "t_y", at: "2026-12-08T10:01:00Z")
        let otherWs = text("m_ws_b", from: "ws_b", ticket: "t_x", at: "2026-12-08T10:01:00Z")
        let reply = text("m_reply", from: "ws_a", ticket: "t_x", at: "2026-12-08T10:00:05.250Z")
        func acted(_ ms: [PhoneMessage], _ us: [TicketUpdate] = []) -> Bool {
            AnswerStatusRules.workspaceActed(since: sent, workspace: "ws_a", ticket: "t_x", messages: ms, updates: us)
        }
        XCTAssertFalse(acted([otherChat, otherWs, older]))
        XCTAssertTrue(acted([otherChat, reply, otherWs, older]), "fractional seconds parse")
        XCTAssertFalse(acted([older, reply]), "newest first: the walk stops at the first older message")
        let update = TicketUpdate(id: "u1", workspace: "ws_a", workspaceName: "A", ticket: "t_x", kind: "working", title: nil, text: "On it",
                                  replyTo: nil, at: "2026-12-08T10:00:03Z")
        XCTAssertTrue(acted([], [update]), "a work update on the ticket counts")
        XCTAssertFalse(AnswerStatusRules.workspaceActed(since: sent, workspace: "ws_a", ticket: nil, messages: [], updates: [update]))
    }

    private func ready() async -> AppModel {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("answer-status-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"),
                             systemAudioControls: false)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        return model
    }

    func testAnAnswerIsSentWithoutWaitingForAFullRefresh() async throws {
        let model = await ready()
        let q = try XCTUnwrap(model.questions.first { !$0.isAllow && !$0.message.body.options.isEmpty })
        let tap = model.hapticCount(.light)
        model.chooseAnswer(q, q.message.body.options[0])
        XCTAssertEqual(model.hapticCount(.light), tap + 1, "the tap is felt at once")
        XCTAssertEqual(model.answerStatus(q), .undo)
        model.undoAnswer(q)
        XCTAssertEqual(model.hapticCount(.light), tap + 2, "Undo is felt too")
        XCTAssertNil(model.answerStatus(q))

        await model.answer(q, with: q.message.body.options[0])
        XCTAssertEqual(model.answers[q.id], q.message.body.options[0])
        XCTAssertEqual(model.answerStatus(q), .sent, "Sent as soon as the relay has it")
        XCTAssertEqual(model.hapticCount(.light), tap + 2, "no haptic when the server answered (owner pick: at the touch only)")
        let reconcile = try XCTUnwrap(model.reconcileTask, "the lists are checked in the back, not before Sent shows")
        await reconcile.value
        XCTAssertNil(model.reconcileTask)
    }

    func testARefusedAnswerShowsNotSentWithRetryAndDiscard() async throws {
        let model = await ready()
        let q = MockRelayTestsFixtures.question   // not on the relay: refused with 404
        let fail = model.hapticCount(.error)
        await model.answer(q, with: "DATE")
        XCTAssertNil(model.answers[q.id])
        guard case .failed(let cid)? = model.answerStatus(q) else { return XCTFail("expected Not sent, got \(String(describing: model.answerStatus(q)))") }
        XCTAssertEqual(model.hapticCount(.error), fail + 1, "error haptic for Not sent")
        XCTAssertNil(model.reconcileTask, "nothing to check after a refusal")

        await model.retryAnswer(cid)
        XCTAssertEqual(model.answerStatus(q), .failed(clientId: cid), "still refused: the same item, same client_id")
        XCTAssertEqual(model.outbox.items.filter { $0.kind == .answer && $0.questionMessageId == q.id }.count, 1)

        model.discardAnswer(cid)
        XCTAssertNil(model.answerStatus(q), "Discard brings the choices back")
        XCTAssertNil(model.queuedAnswers[q.id])
    }
}
