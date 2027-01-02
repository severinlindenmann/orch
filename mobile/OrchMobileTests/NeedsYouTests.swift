import XCTest
@testable import OrchMobile

/// ORCH-5922: what the Needs you list holds, and in which order.
final class NeedsYouTests: XCTestCase {
    private let known: Set<String> = ["ws_a", "ws_b"]

    private func question(_ id: String, _ ws: String = "ws_a", ticket: String? = "t_1", at: String = "2026-12-25T10:00:00Z",
                          questionId: String = "q1", options: [String] = ["Yes", "No"], review: Bool? = nil) -> Question {
        Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: ws, to: "phones", type: "question", createdAt: at, ticket: ticket,
                                          body: QuestionBody(questionId: questionId, title: "Title " + id, text: "Text?", options: options,
                                                             recommended: nil, review: review)), workspaceName: "A")
    }
    private func review(_ id: String, _ ws: String = "ws_a", ticket: String? = "t_1", at: String, round: Int = 1) -> Question {
        question(id, ws, ticket: ticket, at: at, questionId: "review-\(round)", options: ["accept", "changes"], review: true)
    }
    private func item(_ q: Question, answer: String? = nil) -> ConvItem {
        var item = ConvItem(id: q.id, at: q.message.createdAt, side: .them, kind: .question, text: q.message.body.text)
        item.question = q; item.answer = answer
        return item
    }

    func testOnlyOpenQuestionsNameTheirChats() {
        let chats = NeedsYouRules.candidates(questions: [question("m_1"), question("m_2", "ws_b", ticket: nil), question("m_3", ticket: "t_3"),
                                                         review("m_4", ticket: "t_4", at: "2026-12-25T10:00:00Z")],
                                             answers: ["m_3": "Yes"], requests: [], commands: [], known: known)
        XCTAssertEqual(chats, [.topic(workspace: "ws_a", ticket: "t_1"), .general(workspace: "ws_b")])
    }

    func testHoldsAreOldestFirstAcrossWorkspaces() {
        let newer = question("m_new", at: "2026-12-25T12:00:00Z"), older = question("m_old", "ws_b", at: "2026-12-25T09:00:00Z")
        let done = question("m_done", ticket: "t_2")
        let holds = NeedsYouRules.holds([(.topic(workspace: "ws_a", ticket: "t_1"), [item(newer)]),
                                         (.topic(workspace: "ws_b", ticket: "t_1"), [item(older)]),
                                         (.topic(workspace: "ws_a", ticket: "t_2"), [item(done, answer: "Yes")]),
                                         (.general(workspace: "ws_gone"), [item(question("m_gone", "ws_gone", ticket: nil))])],
                                        known: known, answered: [])
        XCTAssertEqual(holds.map(\.id), ["m_old", "m_new"], "an answered one and one of a workspace not on this phone are not there")
        XCTAssertEqual(NeedsYouRules.holds([(.topic(workspace: "ws_a", ticket: "t_1"), [item(newer)])], known: known, answered: ["m_new"]), [])
    }

    func testResultsAreOnePerTicketTheNewestRound() {
        let results = NeedsYouRules.results(
            questions: [review("m_r1", at: "2026-12-25T09:00:00Z"), review("m_r2", at: "2026-12-25T11:00:00Z", round: 2),
                        review("m_other", "ws_b", ticket: "t_9", at: "2026-12-25T10:00:00Z"),
                        review("m_done", ticket: "t_5", at: "2026-12-25T08:00:00Z"), question("m_q")],
            answers: ["m_done": "accept"], requests: [], answered: [], known: known) { ws, t in
                ws == "ws_a" && t == "t_1" ? (title: "Check last year's payment", key: "BNK-9") : nil
            }
        XCTAssertEqual(results.map(\.id), ["m_other", "m_r2"])
        XCTAssertEqual(results.last?.title, "Check last year's payment")
        XCTAssertEqual(results.last?.key, "BNK-9")
        XCTAssertEqual(results.first?.title, "Title m_other", "a ticket the phone does not hold: the question's title")
    }

    func testTheWordsOnACard() {
        XCTAssertEqual(NeedsYouRules.place("Question", workspace: "Pilatus", key: "PIL-44"), "Question · Pilatus · PIL-44")
        XCTAssertEqual(NeedsYouRules.place("Result", workspace: "Bank", key: nil), "Result · Bank")
        XCTAssertEqual(NeedsYouRules.empty, "Nothing needs you.")
    }

    func testTheAppOpensOnNeedsYouUnlessTold() throws {
        let name = "needs-you-\(UUID().uuidString)"
        let d = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        XCTAssertEqual(MainTab.first(d), .needs)
        d.set("chats", forKey: "homeTab"); XCTAssertEqual(MainTab.first(d), .chats)
        d.set("inbox", forKey: "startTab"); XCTAssertEqual(MainTab.first(d), .inbox)
        d.set("settings", forKey: "startTab"); XCTAssertEqual(MainTab.first(d), .chats)
    }

    /// The whole list from the sample workspaces, and an answered card leaves it.
    @MainActor
    func testTheModelListsEveryWorkspaceAndDropsAnAnsweredCard() async throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("needs-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        await model.refresh()
        let before = model.needsYou
        XCTAssertTrue(before.holds.contains { $0.conversation.workspace == MockRelay.pilatus })
        XCTAssertTrue(before.holds.contains { $0.conversation.workspace == MockRelay.reports })
        XCTAssertEqual(before.holds.map(\.item.at), before.holds.map(\.item.at).sorted())
        let friday = try XCTUnwrap(model.questions.first { $0.id == "m_q2friday00000002" })
        await model.answer(friday, with: "Yes")
        XCTAssertFalse(model.needsYou.ids.contains(friday.id))
        XCTAssertEqual(model.needsYou.count, before.count - 1)
    }
}
