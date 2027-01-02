import XCTest
@testable import OrchMobile

/// ORCH-5780: a feed question takes an answer in the person's own words, Discard, and Undo for 2 s; its options show their
/// pictures. Only where the workspace says so (`request.free_text`): an older one gets its options as before.
@MainActor
final class FeedQuestionTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatRead", "v2ReadSent", "v2ClientIds", "v2Choices", "v2KeptCommands"]
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("feedq-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    private func paired(_ items: [PhoneItem], undo: Duration = .seconds(30)) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.undoDelay = undo
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(items); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        return (m, mock)
    }
    private func card(_ item: PhoneItem) -> RequestCard { RequestCard(message: V2Message(item)!) }

    func testWhatTheCardOffers() {
        let today = card(MockV2.ticketQuestion())
        XCTAssertTrue(today.showsWriteOwn && today.showsDiscard)
        let older = card(MockV2.ticketQuestion(freeText: false))
        XCTAssertFalse(older.showsWriteOwn || older.showsDiscard, "an older workspace does not take them")
        XCTAssertFalse(card(MockV2.request()).showsDiscard, "no ticket question")
        let pictures = card(MockV2.pictureQuestion())
        XCTAssertEqual(pictures.options.map { pictures.previewId(for: $0) }, ["a_bbbbbbbbbbbb", nil])
    }

    func testTheWire() {
        let c = card(MockV2.ticketQuestion())
        let own = V2Build.answer(c, option: .own("Call it ordered_on.\nAnd keep the old one."), phone: "ph_iphone0001", clientId: "c1")
        XCTAssertEqual(own["answer"], .object(["option": .string("other"), "text": .string("Call it ordered_on.\nAnd keep the old one."), "client_id": .string("c1")]))
        XCTAssertEqual(own["summary"]?.string, "Call it ordered_on. And keep the old one.", "one line")
        XCTAssertNil(own["body"])
        let gone = V2Build.answer(c, option: .discard, phone: "ph_iphone0001", clientId: "c2")
        XCTAssertEqual(gone["answer"], .object(["option": .string("other"), "text": .string("Discarded"), "client_id": .string("c2")]))
        XCTAssertEqual(gone["body"], .object(["discard": .bool(true)]))
        let picked = V2Build.answer(c, option: c.options[0], phone: "ph_iphone0001", clientId: "c3")
        XCTAssertEqual(picked["answer"], .object(["option": .string("order_date"), "label": .string("order_date"), "client_id": .string("c3")]))
        XCTAssertNil(picked["body"], "a picked option is the same message as before")
        // an option called "Other" has the id the relay reads as own words
        let other = V2Build.answer(c, option: .init(id: "other", label: "Other", recommended: false), phone: "ph_iphone0001", clientId: "c4")
        XCTAssertEqual(other["answer"]?["text"]?.string, "Other")
    }

    func testTheSummaryOfOwnWords() {
        XCTAssertEqual(V2Build.ownSummary("  a\n\n b\tc "), "a b c")
        XCTAssertEqual(V2Build.ownSummary("| a | b |"), "Answered in own words")
        XCTAssertEqual(V2Build.ownSummary("```\nx\n```"), "Answered in own words")
        let long = V2Build.ownSummary(String(repeating: "ü", count: 500))
        XCTAssertEqual(long.unicodeScalars.count, 200); XCTAssertTrue(long.hasSuffix("…"))
    }

    func testOwnWordsAreTheAnswer() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        await m.answerRequest(c, option: .own("Call it ordered_on."))
        XCTAssertEqual(m.v2Accepted[c.id], RequestCard.Option.ownId)
        XCTAssertEqual(m.requestOption(c, id: RequestCard.Option.ownId)?.text, "Call it ordered_on.", "the card shows the words")
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.requests[c.id])), "Answered on the phone · sent")
        let sent = await mock.feedSent
        XCTAssertEqual(sent.first?["answer"]?["text"]?.string, "Call it ordered_on.")
        let items = m.conversationItems(.topic(workspace: MockRelay.pilatus, ticket: "t_7k3f9q"))
        XCTAssertFalse(ConversationRules.openQuestionIds(in: items).contains(c.id))
    }

    /// The relay has the words but its reply was lost: Send again is the same message, other words are another one.
    func testOwnWordsAgainAreTheSameMessage() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        await mock.loseNextFeedReply()
        await m.answerRequest(c, option: .own("ordered_on"))
        XCTAssertNotNil(m.v2Failed[c.id])
        await m.answerRequest(c, option: .own("ordered_on"))
        XCTAssertNotNil(m.v2Accepted[c.id])
        let sent = await mock.feedSent
        XCTAssertEqual(sent.count, 2); XCTAssertEqual(sent[0]["id"], sent[1]["id"])
    }

    /// ORCH-6358: a result from the feed: the changes asked for stay in the chat as the person's message, once.
    func testAnAnsweredResultStaysInTheChat() async throws {
        let plain = MockV2.ticketRequest("m_feedreview00001", ticket: "t_7k3f9q", question: "Is this done?", options: ["accept", "changes"], freeText: false, questionId: "review-1")
        var raw = try XCTUnwrap(plain.message.object); raw["subtype"] = .string("review")
        let (m, _) = try await paired([PhoneItem(message: .object(raw), workspaceName: plain.workspaceName)])
        let c = try XCTUnwrap(m.v2.requests["m_feedreview00001"]); XCTAssertTrue(c.isReview)
        let chat = ConversationID.topic(workspace: MockRelay.pilatus, ticket: "t_7k3f9q")
        XCTAssertFalse(m.conversationItems(chat).contains { ReviewRules.isTrace($0.id) })
        await m.answerRequest(c, option: .own("Make the heading blue"))
        XCTAssertEqual(m.conversationItems(chat).filter { ReviewRules.isTrace($0.id) }.map(\.text), ["Make the heading blue"])
        await m.refresh()
        XCTAssertEqual(m.conversationItems(chat).filter { $0.text == "Make the heading blue" }.count, 1)
    }

    func testUndoSendsNothing() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        m.chooseRequest(c, option: c.options[0])
        XCTAssertEqual(m.v2Chosen[c.id]?.option, c.options[0])
        m.chooseRequest(c, option: c.options[1])
        XCTAssertEqual(m.v2Chosen[c.id]?.option, c.options[0], "one choice at a time")
        m.undoRequest(c.id)
        XCTAssertNil(m.v2Chosen[c.id])
        await m.sendChosenRequest(c.id)
        let sent = await mock.feedSent
        XCTAssertTrue(sent.isEmpty)
        XCTAssertTrue(try XCTUnwrap(m.v2.requests[c.id]).isOpen, "the card asks again")
    }

    func testTheChoiceGoesWhenTheWindowEndsAndWhenTheAppLeaves() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion(), MockV2.pictureQuestion()], undo: .milliseconds(50))
        func until(_ n: Int) async throws {
            for _ in 0..<200 { if await mock.feedSent.count >= n { return }; try await Task.sleep(for: .milliseconds(20)) }
            XCTFail("answer \(n) was not sent")
        }
        let first = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        m.chooseRequest(first, option: first.options[0])
        try await until(1)
        m.undoDelay = .seconds(30)
        let second = try XCTUnwrap(m.v2.requests[MockV2.pictureQuestionId])
        m.chooseRequest(second, option: second.options[1])
        m.sendChosenAnswersNow()
        try await until(2)
        let sent = await mock.feedSent
        XCTAssertEqual(sent.map { $0["answer"]?["label"]?.string }, ["order_date", "Version B"])
    }

    func testDiscardClosesTheQuestion() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        m.chooseRequest(c, option: .discard)
        await m.sendChosenRequest(c.id)
        let sent = await mock.feedSent
        XCTAssertEqual(sent.first?["body"]?["discard"], .bool(true))
        let after = try XCTUnwrap(m.v2.requests[c.id])
        XCTAssertEqual(after.state?.value, "taken_back")
        XCTAssertEqual(V2Words.label(after), "No longer needed")
        XCTAssertFalse(after.needsOK)
    }

    // MARK: the header right after the answer (ORCH-5781)

    func testTheHeaderDropsNeedsYourOKRightAfterTheAnswer() {
        let page = "2026-12-24T09:00:00Z"
        func items(_ state: V2ItemState?) -> [ConvItem] {
            var c = card(MockV2.ticketQuestion()); c.state = state
            var item = ConvItem(id: c.id, at: page, side: .them, kind: .request); item.request = c
            return [item]
        }
        func header(_ its: [ConvItem], page: String) -> TopicStatus? {
            ConversationRules.headerStatus(.waitingOnYou, openQuestions: ConversationRules.openQuestionIds(in: its).count, reviewBar: false,
                                           answered: ConversationRules.isAnsweredSince(page, in: its))
        }
        let answered = V2ItemState(value: "answered", rev: 1, where_: "phone", at: "2026-12-24T09:30:00.120Z", fromRelay: true)
        XCTAssertNil(header(items(nil), page: page), "the open card says it")
        XCTAssertNil(header(items(answered), page: page), "answered: nothing needs the person's OK any more")
        XCTAssertEqual(header(items(answered), page: "2026-12-24T09:40:00Z"), .waitingOnYou, "a newer page says it waits for something else")
        XCTAssertEqual(header(items(V2ItemState(value: "expired", rev: 1, at: "2026-12-24T09:30:00Z")), page: page), .waitingOnYou)
    }
}
