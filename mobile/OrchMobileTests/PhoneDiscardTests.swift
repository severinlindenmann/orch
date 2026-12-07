import XCTest
@testable import OrchMobile

/// Discard on the phone (ORCH-3336, contracts/relay-api.md "Discard on the phone"; vectors/phone-discard-v1.json).
@MainActor
final class PhoneDiscardTests: XCTestCase {
    private let dir = FileManager.default.temporaryDirectory.appendingPathComponent("discard-\(UUID().uuidString)")
    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    private func vector() throws -> [String: Any] {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let data = try Data(contentsOf: root.appendingPathComponent("contracts/vectors/phone-discard-v1.json"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
    }

    private func question(_ body: [String: Any], id: String = "m_dq00000000000001", ticket: String? = "t_7k3f9q") throws -> Question {
        var message: [String: Any] = ["schema": "orch.msg/1", "id": id, "from": "ws_pilatus001", "to": "phones", "type": "question",
                                      "created_at": "2026-11-15T09:00:00Z", "body": body]
        if let ticket { message["ticket"] = ticket }
        return try JSONCoding.decoder.decode(Question.self, from: JSONSerialization.data(withJSONObject: ["workspace_name": "Pilatus", "message": message]))
    }

    private func plain() throws -> Question {
        try question(["question_id": "q1", "text": "Which format?", "options": ["CSV", "XLSX"]])
    }

    private func wire(_ r: AnswerRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: JSONCoding.encoder.encode(r)) as? [String: Any])
    }

    func testTheWireRequestIsTheVectorsDiscard() throws {
        let cases = try XCTUnwrap(vector()["answer_requests"] as? [[String: Any]])
        let want = try XCTUnwrap(cases.first { $0["name"] as? String == "discard" }?["request"] as? [String: Any])
        let r = AnswerRequest(questionMessageId: want["question_message_id"] as! String, answer: QuestionCardRules.discarded,
                              clientId: want["client_id"] as! String, discard: true)
        XCTAssertEqual(try wire(r) as NSDictionary, want as NSDictionary)
        // every other answer stays byte-identical: no discard key at all
        let old = try wire(AnswerRequest(questionMessageId: "m_dq00000000000001", answer: "yes", clientId: "c"))
        XCTAssertNil(old["discard"])
    }

    func testTheOutboxSendsDiscardOnlyForADiscard() throws {
        let box = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_a")
        let q = try plain()
        let item = box.enqueueAnswer(question: q, answer: QuestionCardRules.discarded, discard: true)
        let r = Outbox.answerRequest(for: item)
        XCTAssertEqual(r.discard, true)
        XCTAssertEqual(r.answer, "Discarded")
        XCTAssertNil(r.verdict)
        box.flushWrites()
        let again = Outbox(directory: dir.appendingPathComponent("outbox"), phone: "ph_a")
        XCTAssertEqual(again.items.first?.discard, true, "a discard waiting on the phone survives a restart")

        let other = Outbox(directory: dir.appendingPathComponent("outbox2"), phone: "ph_a")
        let answer = other.enqueueAnswer(question: try question(["question_id": "q2", "text": "Go?", "options": ["yes", "no"]], id: "m_dq00000000000009"),
                                         answer: "yes")
        XCTAssertNil(Outbox.answerRequest(for: answer).discard)
    }

    func testDiscardShowsOnlyOnAPlainTicketQuestion() throws {
        XCTAssertTrue(QuestionCardRules.showsDiscard(try plain()))
        XCTAssertTrue(QuestionCardRules.showsDiscard(try question(["question_id": "q12", "text": "Anything else?", "options": []])))
        XCTAssertFalse(QuestionCardRules.showsDiscard(try question(["question_id": "review-3", "text": "Is this done?",
                                                                     "options": ["accept", "changes"], "review": true])), "a review round")
        XCTAssertFalse(QuestionCardRules.showsDiscard(try question(["question_id": "proposal-m_dq00000000000003", "title": "Make a ticket",
                                                                     "text": "Ready?", "options": ["make", "not_now"],
                                                                     "proposal": "make_ticket"], id: "m_dq00000000000003", ticket: nil)),
                       "a ticket proposal")
        XCTAssertFalse(QuestionCardRules.showsDiscard(try question(["question_id": "q1", "text": "May it start?",
                                                                     "options": ["once", "always", "no"], "allow_question": true])),
                       "a permission")
        XCTAssertFalse(QuestionCardRules.showsDiscard(try question(["question_id": "q1", "text": "OK?", "options": ["yes"]], ticket: nil)),
                       "no ticket")
        XCTAssertFalse(QuestionCardRules.isTicketQuestion("q"))
        XCTAssertFalse(QuestionCardRules.isTicketQuestion("q١"), "only ASCII digits")
    }
}
