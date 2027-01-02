@testable import OrchMobile
import CryptoKit
import UserNotifications
import XCTest

/// ORCH-5927: a plain question with two or three short options is answered from buttons on its notification, after
/// Face ID, and a tap takes it back; every other question opens the app.
@MainActor
final class NoticeAnswerTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatRead", "v2ReadSent", "v2ClientIds", "v2KeptCommands", HeldAnswer.key]
    private let ws = MockRelay.pilatus, id = MockV2.dayQuestionId
    private var said: [AnswerNotice] = []

    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("notice-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory(); said = []
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }

    private func paired(hold: Duration = .milliseconds(300)) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.heldDelay = hold
        m.noticeSaid = { [weak self] _, _, n in self?.said.append(n) }
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        XCTAssertTrue(m.trust.accept(ws, key: MockRelay.pilatusKey.publicKey, name: "Pilatus"))
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2([MockV2.dayPush]); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        return (m, mock)   // no refresh: as when iOS starts the app for the tap
    }
    private func envelope() throws -> Any { FeedCheck.plain(try XCTUnwrap(MockV2.dayPush.message["envelope"])) }
    private func saw(_ title: String = "Pilatus", subtitle: String = "", _ body: String? = nil, category: String? = nil) -> NoticeWords {
        .init(title: title, subtitle: subtitle, body: body ?? words, category: category ?? PushAnswer.categoryId(id))
    }
    private var words: String { "PIL-13 · " + (MockV2.dayQuestion().message["summary"]?.string ?? "") }
    private func tap(_ m: AppModel, _ option: String = "friday", envelope e: Any? = nil, shown: NoticeWords? = nil) async throws {
        await m.answerFromNotice(messageId: id, workspace: ws, shown: shown ?? saw(),
                                 envelope: try e ?? envelope(), option: option)
    }
    private func answers(_ mock: MockRelay) async -> [String] {
        await mock.feedSent.compactMap { $0["answer"]?["option"]?.string }
    }

    // MARK: which questions get buttons

    private func checked(_ item: PhoneItem, _ change: (inout [String: JSONValue]) -> Void = { _ in }) throws -> [String: MessageSignature.JSON] {
        var o = try XCTUnwrap(item.message.object); change(&o)
        return try MessageSignature.readStrictJSON([UInt8](JSONValue.object(o).canonical.utf8))
    }
    private func question(_ options: [String]) -> PhoneItem { MockV2.ticketRequest(id, ticket: "t_7k3f9q", question: "Which one?", options: options) }

    func testOnlyAPlainShortQuestionGetsButtons() throws {
        XCTAssertEqual(PushAnswer.choices(try checked(MockV2.dayQuestion())), [.init(id: "friday", label: "Friday"), .init(id: "monday", label: "Monday")])
        XCTAssertEqual(PushAnswer.choices(try checked(question(["A", "B", "C"]))).count, 3)
        for no in [["A"], ["A", "B", "C", "D"], ["A", String(repeating: "x", count: PushAnswer.maxLabel + 1)], ["A", "B\nC"], ["Same", "Same"], ["Once", "Always"]] {
            XCTAssertEqual(PushAnswer.choices(try checked(question(no))), [], "\(no)")
        }
        XCTAssertEqual(PushAnswer.choices(try checked(MockV2.pictureQuestion())), [], "its options are pictures")
        let q = MockV2.dayQuestion()
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["details"] = .string("If you wait: the slot goes.") }), [], "there is more to read")
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["body"] = .object(["question_id": .string("q1"), "because": .string("It is free.")]) }).count, 2,
                       "why an answer is suggested takes no button away (ORCH-6361)")
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["attachments"] = .array([.object(["id": .string("a_bbbbbbbbbbbb")])]) }), [], "a file to look at")
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["subtype"] = .string("review") }), [], "a review")
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["body"] = .object(["question_id": .string("q1"), "allow_question": .bool(true)]) }), [], "a permission")
        let full = String(repeating: "x", count: PushAnswer.maxQuestion)
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["summary"] = .string(full) }).count, 2)
        XCTAssertEqual(PushAnswer.choices(try checked(q) { $0["summary"] = .string(full + "x") }), [], "the notification would cut it")
        XCTAssertEqual(PushCheck.line(full, updateTitle: nil, key: "ABCD-123456789"), "ABCD-123456789 · " + full, "the longest one shows whole")
        let late = MockV2.ticketRequest(id, ticket: "t_7k3f9q", question: "Q", options: ["A", "B"], expiresAt: "2026-01-01T00:00:00Z")
        XCTAssertEqual(PushAnswer.choices(try checked(late)), [], "too late")
    }

    func testTheRecommendedOptionComesFirst() throws {
        let m = try checked(MockV2.dayQuestion()) {
            $0["request"] = .object(["respondents": .array([.string("human:owner")]), "options": .array([
                .object(["id": .string("monday"), "label": .string("Monday")]),
                .object(["id": .string("friday"), "label": .string("Friday"), "recommended": .bool(true)])])])
        }
        XCTAssertEqual(PushAnswer.choices(m).map(\.id), ["friday", "monday"])
    }

    func testTheButtonsAskForFaceIDAndTheTicketOpensTheApp() {
        let c = PushAnswer.category(id, [.init(id: "friday", label: "Friday"), .init(id: "monday", label: "Monday")])
        XCTAssertEqual(c.actions.map(\.title), ["Friday", "Monday", "Open the ticket"])
        XCTAssertTrue(c.actions.dropLast().allSatisfy { $0.options == [.authenticationRequired] }, "a locked phone asks first, the app stays closed")
        XCTAssertEqual(c.actions.last?.options, [.foreground])
        XCTAssertEqual(c.actions.map { PushAnswer.option(of: $0.identifier) }, ["friday", "monday", nil])
        XCTAssertNil(PushAnswer.option(of: UNNotificationDefaultActionIdentifier))
    }

    func testOnlyACheckedPushHasButtons() throws {
        let raw = try XCTUnwrap(MessageSignature.b64urlDecodeStrict(MockRelay.pilatusKey.publicKey))
        let info: [String: Any] = ["message_id": id, "workspace": ws, "key": "PIL-13", "envelope": try envelope()]
        func shown(_ info: [String: Any], _ accepted: [String: [[UInt8]]], names: [String: String]? = nil) -> PushCheck.Shown {
            PushCheck.decide(info, title: "Pilatus", body: "x", me: "ph_iphone0001", accepted: accepted, names: names ?? [ws: "Pilatus"], nowMs: MessageSigner.nowMs())
        }
        XCTAssertEqual(shown(info, [ws: [raw]]).choices.map(\.label), ["Friday", "Monday"])
        XCTAssertEqual(shown(info, [:]).choices, [], "not accepted on this phone")
        XCTAssertEqual(shown(info, [ws: [raw]], names: [:]).choices, [], "no name saved at Accept")
        var moved = info; moved["key"] = "PIL-99"
        XCTAssertEqual(shown(moved, [ws: [raw]]).choices, [], "another ticket's key above the question")
        var other = info; other["message_id"] = "m_anotherquestion1"
        XCTAssertEqual(shown(other, [ws: [raw]]).choices, [], "the question that came with it is another one")
    }

    func testTheNewestQuestionsKeepTheirButtons() {
        let store = UserDefaults(suiteName: "notice-answer-tests")!; store.removePersistentDomain(forName: "notice-answer-tests")
        XCTAssertEqual(PushAnswer.recentIds(adding: "a", in: store), ["a"])
        XCTAssertEqual(PushAnswer.recentIds(adding: "b", in: store), ["a", "b"])
        XCTAssertEqual(PushAnswer.recentIds(adding: "a", in: store), ["b", "a"])
        for i in 0..<30 { _ = PushAnswer.recentIds(adding: "x\(i)", in: store) }
        XCTAssertEqual(PushAnswer.recentIds(adding: "last", in: store).count, 20)
    }

    // MARK: the answer

    func testTheAnswerWaitsThenGoes() async throws {
        let (m, mock) = try await paired(hold: .milliseconds(600))
        let run = Task { try await tap(m) }
        try await Task.sleep(for: .milliseconds(250))
        let early = await answers(mock)
        XCTAssertEqual(early, [], "still to be taken back")
        XCTAssertEqual(m.v2Chosen[id]?.option.id, "friday", "the card in the app shows it with Undo")
        XCTAssertEqual(said, [.answered("Friday")])
        try await run.value
        let sent = await answers(mock)
        XCTAssertEqual(sent, ["friday"])
        XCTAssertEqual(said.last?.title, "Answered: Friday")
        XCTAssertNotEqual(said.last?.body, "Tap to take it back.", "too late now")
        XCTAssertTrue(HeldAnswer.all.isEmpty)
    }

    func testATapTakesItBack() async throws {
        let (m, mock) = try await paired(hold: .milliseconds(500))
        let run = Task { try await tap(m) }
        try await Task.sleep(for: .milliseconds(200))
        m.sendChosenAnswersNow()   // coming back to the app must not send it
        XCTAssertTrue(m.takeBackHeld(id))
        try await run.value
        let sent = await answers(mock)
        XCTAssertEqual(sent, [])
        XCTAssertNil(m.v2Chosen[id])
        XCTAssertFalse(m.takeBackHeld(id), "nothing left")
        await m.refresh()
        XCTAssertEqual(m.v2.requests[id]?.isOpen, true, "the question asks again")
    }

    func testUndoOnTheCardTakesItBackToo() async throws {
        let (m, mock) = try await paired(hold: .milliseconds(500))
        let run = Task { try await tap(m, "monday") }
        try await Task.sleep(for: .milliseconds(200))
        m.undoRequest(id)
        try await run.value
        let sent = await answers(mock)
        XCTAssertEqual(sent, [])
    }

    func testAnsweredElsewhereMeanwhile() async throws {
        let (m, mock) = try await paired()
        await mock.settledElsewhere(of: id, from: ws, value: "answered", where_: "browser")
        try await tap(m)
        XCTAssertEqual(said.last, .already)
        let sent = await answers(mock)
        XCTAssertEqual(sent, [])
    }

    func testAChangedOrUnknownOptionIsNeverSent() async throws {
        let (m, mock) = try await paired()
        try await tap(m, "sunday")
        var e = try XCTUnwrap(try envelope() as? [String: Any]); e["sig"] = String(repeating: "A", count: 86)
        try await tap(m, "friday", envelope: e)
        XCTAssertEqual(said, [.open, .open])
        let sent = await answers(mock)
        XCTAssertEqual(sent, [])
    }

    func testAPushThatShowedOtherWordsIsNeverAnswered() async throws {
        let (m, mock) = try await paired()
        try await tap(m, shown: saw("Pilatus", "PIL-13 · Shall we meet?"))
        try await tap(m, shown: saw("Shall we meet?"))
        try await tap(m, shown: saw(subtitle: "Shall we meet?"))
        try await tap(m, shown: saw("Pilatus", words.replacingOccurrences(of: "PIL-13", with: "PIL-99")))
        try await tap(m, shown: saw(category: PushAnswer.categoryId("m_anotherquestion1")))   // another question's buttons
        XCTAssertEqual(said, Array(repeating: .open, count: 5))
        let sent = await answers(mock)
        XCTAssertEqual(sent, [])
        XCTAssertTrue(HeldAnswer.all.isEmpty)
    }

    func testAnAnswerAStoppedAppLeftBehindIsSentAtTheNextStart() async throws {
        let (m, mock) = try await paired()
        let q = try checked(MockV2.dayQuestion())
        HeldAnswer.all = [id: HeldAnswer(question: .object(q.mapValues(FeedCheck.value)), workspaceName: "Pilatus", option: "monday")]
        await m.sendLeftHeld()
        let sent = await answers(mock)
        XCTAssertEqual(sent, ["monday"])
        XCTAssertTrue(HeldAnswer.all.isEmpty)
    }
}
