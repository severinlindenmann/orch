import XCTest
@testable import OrchMobile

/// ORCH-6352: Read all and Mark as read take the entries out of Needs you and its number; nothing is answered.
@MainActor
final class NeedsReadTests: XCTestCase {
    private let pilatus = MockRelay.pilatus, reports = MockRelay.reports
    private static let kept = [NeedsRead.defaultsKey, HiddenWorkspaces.defaultsKey, AppModel.readAllKey, ReadMarks.key, "v2ReadSent", "mockReview"]
    private var dir = URL(fileURLWithPath: "/")

    override func setUp() async throws {
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("needs-read-\(UUID().uuidString)")
    }
    override func tearDown() async throws {
        ReadMarks.flush()
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        try? FileManager.default.removeItem(at: dir)
    }
    private func ready() async -> AppModel {
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        model.readAllDelay = .seconds(600)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        await model.refresh()
        return model
    }

    func testReadAllEmptiesNeedsYouOfThatWorkspaceAndUndoBringsItBack() async {
        UserDefaults.standard.set(true, forKey: "mockReview")
        let m = await ready(), before = m.needsYou
        XCTAssertGreaterThan(before.of(pilatus).holds.count, 0, "the sample has a question there")
        XCTAssertGreaterThan(before.of(pilatus).results.count, 0, "and a result to check")
        XCTAssertGreaterThan(before.of(reports).count, 0)
        XCTAssertTrue(m.readAll(pilatus))
        XCTAssertEqual(m.needsYou.of(pilatus).count, 0, "the list and its red number")
        XCTAssertEqual(m.needsYou.of(reports), before.of(reports), "only this workspace")
        XCTAssertEqual(m.needsSplit.read.count, before.of(pilatus).count, "N read, still open")
        XCTAssertEqual(m.needsOpen.count, before.count)
        XCTAssertTrue(m.answers.isEmpty, "nothing is answered")
        XCTAssertTrue(m.readAllUndo != nil)
        m.undoReadAll()
        XCTAssertEqual(m.needsYou, before)
        XCTAssertTrue(m.needsRead.marks.isEmpty)
    }

    func testReadAllWorksWhenOnlyAQuestionIsLeft() async throws {
        let m = await ready()
        XCTAssertTrue(m.readAll(pilatus)); m.undoReadAll()
        // every chat read by opening it: the question still waits
        for id in [ConversationID.general(workspace: pilatus)] + (m.allWorkspaceSummaries.first { $0.id == pilatus }?.topics.map(\.id) ?? []) { m.markRead(id) }
        let left = m.needsYou.of(pilatus).count
        XCTAssertGreaterThan(left, 0, "opening a ticket never takes its question off the list")
        XCTAssertTrue(m.readAll(pilatus), "there is still something to read")
        XCTAssertEqual(m.needsYou.of(pilatus).count, 0)
        XCTAssertFalse(m.readAll(pilatus), "now there is nothing")
    }

    func testMarkAsReadIsOneTicketAndItsQuestionStaysOpenThere() async throws {
        let m = await ready(), before = m.needsYou
        let hold = try XCTUnwrap(before.holds.first { $0.conversation.ticket != nil })
        XCTAssertTrue(m.canMarkAsRead(hold.conversation))
        XCTAssertTrue(m.markAsRead(hold.conversation))
        XCTAssertFalse(m.needsYou.ids.contains(hold.id))
        XCTAssertEqual(m.needsYou.count, before.count - before.of(hold.conversation.workspace, chat: hold.conversation).count, "the other tickets stay")
        XCTAssertEqual(m.unread(hold.conversation), 0)
        XCTAssertFalse(m.canMarkAsRead(hold.conversation))
        let items = m.conversationItems(hold.conversation)
        let i = try XCTUnwrap(items.firstIndex { $0.id == hold.id })
        XCTAssertTrue(ConversationRules.isOpenQuestion(index: i, in: items), "in the ticket it still stands with its buttons")
        m.undoReadAll()
        XCTAssertEqual(m.needsYou, before)
    }

    func testItStaysReadAfterARestartAndSignOutForgetsIt() async {
        let m = await ready()
        m.readAll(pilatus)
        let again = await ready()
        XCTAssertEqual(again.needsYou.of(pilatus).count, 0)
        XCTAssertGreaterThan(again.needsSplit.read.count, 0)
        await again.signOut()
        XCTAssertTrue(again.needsRead.marks.isEmpty)
        XCTAssertEqual(NeedsRead.load(), NeedsRead())
    }

    // MARK: the pure rules

    private func question(_ id: String, _ text: String = "Text?", ticket: String = "t_1", options: [String] = ["Yes", "No"]) -> NeedsYouRules.Hold {
        let q = Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: "ws_a", to: "phones", type: "question", createdAt: "2026-12-25T10:00:00Z",
                                                  ticket: ticket, body: QuestionBody(questionId: "q1", title: "T", text: text, options: options, recommended: nil)),
                         workspaceName: "A")
        var item = ConvItem(id: id, at: q.message.createdAt, side: .them, kind: .question, text: text)
        item.question = q
        return .init(conversation: .topic(workspace: "ws_a", ticket: ticket), item: item)
    }
    private func result(_ id: String, at: String) -> NeedsYouRules.Result { .init(id: id, workspace: "ws_a", ticket: "t_9", key: nil, title: "R", at: at) }

    func testANewAndAChangedQuestionComeBack() {
        var read = NeedsRead()
        let old = NeedsYouRules.List(holds: [question("m_1")], results: [result("m_r1", at: "2026-12-25T10:00:00Z")])
        read.add(old.marks)
        XCTAssertEqual(NeedsYouRules.split(old, read: read).left.count, 0)
        let now = NeedsYouRules.List(holds: [question("m_1"), question("m_2")], results: [result("m_r2", at: "2026-12-26T10:00:00Z")])
        XCTAssertEqual(NeedsYouRules.split(now, read: read).left.ids, ["m_2", "m_r2"], "a new question on the same ticket, a new round of the review")
        XCTAssertEqual(NeedsYouRules.split(.init(holds: [question("m_1", "Another text?")]), read: read).left.ids, ["m_1"], "changed words")
        XCTAssertEqual(NeedsYouRules.split(.init(holds: [question("m_1", options: ["Yes", "Later"])]), read: read).left.ids, ["m_1"], "changed answers")
    }

    func testTheRecordIsStableAndBounded() throws {
        XCTAssertEqual(NeedsRead.stamp(["a", "b"]), NeedsRead.stamp(["a", "b"]))
        XCTAssertEqual(NeedsRead.stamp([]), "cbf29ce484222325", "the same after a restart and an update")
        XCTAssertNotEqual(NeedsRead.stamp(["ab", "c"]), NeedsRead.stamp(["a", "bc"]))
        var r = NeedsRead()
        r.add((0..<1200).map { .init(id: "m_\($0)", stamp: "s") })
        XCTAssertEqual(r.marks.count, NeedsRead.limit); XCTAssertEqual(r.marks.last?.id, "m_1199")
        r.add([.init(id: "m_1199", stamp: "new")])
        XCTAssertEqual(r.marks.filter { $0.id == "m_1199" }.map(\.stamp), ["new"])
        r.remove([.init(id: "m_1199", stamp: "new")])
        XCTAssertFalse(r.marks.contains { $0.id == "m_1199" })
        XCTAssertEqual(NeedsYouRules.readLine(3), "3 read, still open")
    }

    func testAWorkspaceRowAsksOnlyForWhatIsNotRead() {
        func topic(_ title: String, _ t: String, _ at: String) -> TopicSummary {
            TopicSummary(id: .topic(workspace: "ws_a", ticket: t), title: title, key: nil, status: .waitingOnYou, lastLine: "x", lastAt: at, unread: 0, isStarting: false, ticket: nil)
        }
        let ws = Workspace(id: "ws_a", name: "A", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 2)
        let s = WorkspaceSummary(workspace: ws, presence: .unknown, general: ConversationSummary(id: .general(workspace: "ws_a"), lastLine: "", lastAt: nil, unread: 0),
                                 topics: [topic("Newer", "t_1", "2026-12-26T10:00:00Z"), topic("Older", "t_2", "2026-12-25T10:00:00Z")], openQuestions: 2)
        // counted from what Needs you lists, not from the workspace's own number (2 here): after Read all nothing is left
        XCTAssertEqual(WorkspacesListRules.asking(.init(holds: [question("m_1")])), 1)
        XCTAssertEqual(WorkspacesListRules.asking(.init()), 0)
        let read = NeedsYouRules.List(holds: [question("m_1")])
        XCTAssertEqual(WorkspacesListRules.waiting(s, read: read.tickets)?.title, "Older")
        XCTAssertEqual(WorkspacesListRules.waiting(s)?.title, "Newer")
    }
}
