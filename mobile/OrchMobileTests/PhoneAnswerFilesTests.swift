import XCTest
@testable import OrchMobile

/// ORCH-6312: files and the answer that names them leave together or neither does, also when the app is closed, the
/// network goes or another question is tapped during the upload; never twice, never to another question.
@MainActor
final class PhoneAnswerFilesTests: XCTestCase {
    private var dir: URL!
    private var out: URL { dir.appendingPathComponent("out") }
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatRead", "v2ReadSent", "v2ClientIds", "v2Choices", "v2KeptCommands"]
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("answerfiles-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }

    // MARK: Helpers

    private func paired(feed: Bool = true) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: out, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.signIn(address: AppModel.demoAddress, phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        if feed {
            await mock.seedV2([MockV2.ticketQuestion()]); await mock.setFeedOn(true)
            m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        }
        await m.refresh()
        return (m, mock)
    }
    private func picture(_ name: String = "pot.jpg") throws -> DraftFile {
        let url = dir.appendingPathComponent(name); try Data(repeating: 7, count: 400).write(to: url)
        return DraftFile(url: url, kind: .image, name: name, mime: "image/jpeg")
    }
    private func card(_ m: AppModel) throws -> (RequestCard, SendTarget) {
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        return (c, .topic(workspace: c.owner, ticket: try XCTUnwrap(c.message.ticketId)))
    }
    private func give(_ m: AppModel, _ c: RequestCard, _ target: SendTarget, typed: String = "The blue one") async throws {
        try await m.answerRequest(c, words: AnswerFiles.words(typed, names: ["pot.jpg"]), typed: typed, files: [try picture()], in: target)
    }
    /// An older question of the sample data that is open, in another chat than the feed question, and its chat.
    private func older(_ m: AppModel) throws -> (Question, SendTarget) {
        let taken = V2Message(MockV2.ticketQuestion())?.ticketId
        let q = try XCTUnwrap(m.questions.first { !$0.isReview && $0.message.ticket != nil && $0.message.ticket != taken && m.answers[$0.id] == nil })
        return (q, .topic(workspace: q.message.from, ticket: q.message.ticket!))
    }
    private func until(_ what: String, _ done: () async -> Bool) async {
        for _ in 0..<500 { if await done() { return }; try? await Task.sleep(for: .milliseconds(10)) }
        XCTFail("never: " + what)
    }
    private func answers(_ mock: MockRelay) async -> [JSONValue] { await mock.feedSent.filter { $0["subtype"]?.string == "answer" } }
    private func files(_ mock: MockRelay) async -> [SendRequest] { await mock.requests.filter { $0.attachments != nil } }

    // MARK: Together

    func testTheFilesGoFirstAndTheAnswerRightAfter() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        try await give(m, c, target)
        await until("taken") { m.v2Accepted[c.id] != nil }
        let file = await files(mock), said = await answers(mock)
        XCTAssertEqual(file.map { $0.attachments?.map(\.name) }, [["pot.jpg"]]); XCTAssertEqual(file.first?.ticket, c.message.ticketId)
        XCTAssertNil(file.first?.text, "no words: a workspace would take them as the answer")
        XCTAssertEqual(said.count, 1); XCTAssertEqual(said.first?["answer"]?["text"]?.string, "The blue one\nSee pot.jpg")
        XCTAssertEqual(said.first?["reply_to"]?.string, c.id)
        XCTAssertNil(m.keptAnswer(to: c.id))
    }

    func testAnOlderQuestionTakesFilesTheSameWay() async throws {
        let (m, mock) = try await paired(feed: false); let (q, target) = try older(m)
        try await m.answerWithFiles([try picture()], to: q.id, question: q, answer: "Blue\nSee pot.jpg", typed: "Blue", in: target)
        await until("answered") { m.answers[q.id] != nil }
        let said = await mock.answerRequests.filter { $0.questionMessageId == q.id }, file = await files(mock)
        XCTAssertEqual(said.map(\.answer), ["Blue\nSee pot.jpg"]); XCTAssertEqual(file.count, 1)
    }

    // MARK: Closed in the middle

    func testClosingTheAppDuringTheUploadLosesNothing() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.holdUploads(true)
        try await give(m, c, target)
        await until("uploading") { await mock.uploadCalls > 0 }
        // the app is closed here: what counts is what is on the disk
        Outbox.flushAllWrites()
        let kept = Outbox(directory: out, phone: try XCTUnwrap(m.phoneId))
        XCTAssertEqual(kept.items.map(\.kind), [.send, .answer])
        let answer = try XCTUnwrap(kept.items.last)
        XCTAssertEqual(answer.after, kept.items.first?.clientId); XCTAssertEqual(answer.typedWords, "The blue one"); XCTAssertEqual(answer.questionMessageId, c.id)
        XCTAssertFalse(answer.joinReady, "it does not leave before its files")
        XCTAssertTrue(FileManager.default.fileExists(atPath: kept.fileURL(kept.items[0], kept.items[0].files[0]).path))
        // opened again: both go, files first
        let relay = MockRelay(today: true); var order: [String] = []
        let route = Outbox.AnswerRoute(sendFeed: { msg in
            order.append("answer " + (msg["reply_to"]?.string ?? "")); let there = await relay.requests.count; XCTAssertEqual(there, 1)
        })
        let events = await kept.flush(using: relay, route: route)
        XCTAssertEqual(order, ["answer " + c.id]); XCTAssertEqual(events.last, .feedAnswered(cardId: c.id))
        XCTAssertEqual(kept.items.map(\.kind), [.send], "only the sent file waits to be listed")
        await kept.flush(using: relay, route: route)
        XCTAssertEqual(order.count, 1, "sent once only")
        await mock.holdUploads(false); await until("over") { m.sendingAnswers.isEmpty }
    }

    func testClosedBetweenFilesAndAnswerSendsTheAnswerOnly() async throws {
        let box = Outbox(directory: out, phone: "ph_a"), relay = MockRelay(today: true)
        let item = try box.enqueueAnswer(to: "m_q", feed: .object(["id": .string("m_x")]), answer: "a", typed: "a", files: [try picture()],
                                                       in: .general(workspace: MockRelay.pilatus))
        let first = await box.flush(using: relay, route: .init(sendFeed: { _ in throw URLError(.networkConnectionLost) }))
        XCTAssertTrue(first.contains(.offline))
        box.flushWrites()
        let again = Outbox(directory: out, phone: "ph_a"); var said = 0
        XCTAssertNil(again.item(clientId: item.clientId)?.after)
        await again.flush(using: relay, route: .init(sendFeed: { _ in said += 1 }))
        let sent = await relay.requests.count
        XCTAssertEqual(said, 1); XCTAssertEqual(sent, 1, "the files are not sent a second time")
    }

    // MARK: Network lost

    func testOfflineBothWaitAndGoTogetherLater() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.setOffline(true)
        try await give(m, c, target)
        await until("tried") { m.sendingAnswers.isEmpty }
        XCTAssertEqual(m.keptAnswer(to: c.id)?.isWaiting, true)
        let none = await files(mock).count + answers(mock).count
        XCTAssertEqual(none, 0)
        await mock.setOffline(false); await m.refresh()
        await until("taken") { m.v2Accepted[c.id] != nil }
        let file = await files(mock), said = await answers(mock)
        XCTAssertEqual(file.count, 1); XCTAssertEqual(said.count, 1)
    }

    func testALostReplyIsTheSameAnswerAgain() async throws {
        let (m, mock) = try await paired(feed: false); let (q, target) = try older(m)
        await mock.setLoseNextAnswerReply()
        try await m.answerWithFiles([try picture()], to: q.id, question: q, answer: "Blue", typed: "Blue", in: target)
        await until("tried") { m.sendingAnswers.isEmpty }
        await m.flushOutbox()
        let said = await mock.answerRequests.filter { $0.questionMessageId == q.id }
        XCTAssertEqual(said.count, 2); XCTAssertEqual(Set(said.map(\.clientId)).count, 1); XCTAssertEqual(m.answers[q.id], "Blue")
    }

    // MARK: Another question

    func testAnotherQuestionDuringTheUploadTakesNothingAway() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m); let (q, other) = try older(m)
        await mock.holdUploads(true)
        let file = try picture()
        try await m.answerRequest(c, words: "The blue one\nSee pot.jpg", typed: "The blue one", files: [file], in: target)
        try FileManager.default.removeItem(at: file.url)          // the composer cleans up when another question is tapped
        await m.answer(q, with: "Tuesday")
        await mock.holdUploads(false)
        await until("taken") { m.v2Accepted[c.id] != nil }
        let said = await answers(mock), old = await mock.answerRequests
        XCTAssertEqual(said.map { $0["reply_to"]?.string }, [c.id]); XCTAssertEqual(old.map(\.questionMessageId), [q.id]); XCTAssertEqual(old.map(\.answer), ["Tuesday"])
        XCTAssertNotEqual(target, other)
    }

    func testOneAnswerPerQuestion() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.holdUploads(true)
        try await give(m, c, target)
        do { try await give(m, c, target, typed: "The red one"); XCTFail("one answer per question") } catch { XCTAssertTrue(error is Outbox.AnswerOnItsWay) }
        m.chooseRequest(c, option: try XCTUnwrap(c.options.first)); XCTAssertNil(m.v2Chosen[c.id], "one is on its way")
        XCTAssertEqual(m.outbox.items.count, 2)
        await mock.holdUploads(false)
        await until("taken") { m.v2Accepted[c.id] != nil }
        let said = await answers(mock)
        XCTAssertEqual(said.map { $0["answer"]?["text"]?.string }, ["The blue one\nSee pot.jpg"])
    }

    // MARK: Refused, closed, too slow

    func testARefusedFileMarksTheAnswerNotSentAndTryAgainSendsBothOnce() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.queueSendFailures([403])
        try await give(m, c, target)
        await until("refused") { m.keptAnswer(to: c.id)?.failure != nil }
        let none = await answers(mock)
        XCTAssertTrue(none.isEmpty)
        await m.retryAnswer(try XCTUnwrap(m.keptAnswer(to: c.id)).clientId)
        let file = await files(mock), said = await answers(mock)
        XCTAssertEqual(file.count, 1); XCTAssertEqual(said.count, 1); XCTAssertNotNil(m.v2Accepted[c.id])
    }

    func testDroppingTheFilesDropsTheAnswerAndGivesTheWordsBack() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.queueSendFailures([403])
        try await give(m, c, target)
        await until("refused") { m.keptAnswer(to: c.id)?.failure != nil }
        m.discardSend(try XCTUnwrap(m.keptAnswer(to: c.id)?.after))
        XCTAssertTrue(m.outbox.items.isEmpty); XCTAssertEqual(m.drafts[.init(target: target)], "The blue one")
    }

    func testWordsComeBackBelowWhatIsTypedAndAreOnTheDisk() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        await mock.queueSendFailures([403])
        try await give(m, c, target)
        await until("refused") { m.keptAnswer(to: c.id)?.failure != nil }
        m.drafts[.init(target: target)] = "Something new"
        m.chooseRequest(c, option: try XCTUnwrap(c.options.first)); await m.sendChosenRequest(c.id)   // an option instead
        XCTAssertTrue(m.outbox.items.isEmpty)
        XCTAssertEqual(DraftStore(besideOutbox: out)[.init(target: target)], "Something new\nThe blue one")
        let said = await answers(mock)
        XCTAssertEqual(said.count, 1); XCTAssertNil(said.first?["answer"]?["text"])
    }

    func testARefusedAnswerWhoseQuestionClosedDoesNotStay() async throws {
        let (m, mock) = try await paired(feed: false); let (q, target) = try older(m)
        await mock.queueAnswerFailures([422])
        try await m.answerWithFiles([try picture()], to: q.id, question: q, answer: "Blue", typed: "Blue", in: target)
        await until("refused") { m.outbox.items.contains { $0.kind == .answer && $0.failure != nil } }
        _ = try await mock.answer(AnswerRequest(questionMessageId: q.id, answer: "DATE", clientId: "another-phone"))
        let id = try XCTUnwrap(m.outbox.items.first { $0.kind == .answer }).clientId
        await m.retryAnswer(id)
        XCTAssertNil(m.outbox.item(clientId: id)); XCTAssertEqual(m.answers[q.id], "DATE"); XCTAssertEqual(m.drafts[.init(target: target)], "Blue")
    }

    func testAQuestionThatClosedMeanwhileGetsNoLonelyFiles() async throws {
        let box = Outbox(directory: out, phone: "ph_a"), relay = MockRelay(today: true)
        let target = SendTarget.topic(workspace: MockRelay.pilatus, ticket: "t_7k3f9q")
        _ = try box.enqueueAnswer(to: "m_q", feed: .object([:]), answer: "a\nSee pot.jpg", typed: "a", files: [try picture()], in: target)
        var asked = 0, back: [String?] = []                                                     // open when the upload starts, closed when it ends
        let events = await box.flush(using: relay, route: .init(sendFeed: { _ in XCTFail("closed") }, isClosed: { _ in asked += 1; return asked > 1 }, closed: { back.append($0.typedWords); XCTAssertEqual($0.answerChat, target) }))
        let sent = await relay.requests
        XCTAssertEqual(back, ["a"]); XCTAssertEqual(events.count, 1); XCTAssertTrue(sent.isEmpty); XCTAssertTrue(box.items.isEmpty)
    }

    func testAnsweredElsewhereFirstGivesTheWordsBack() async throws {
        let box = Outbox(directory: out, phone: "ph_a"), relay = MockRelay(today: true), target = SendTarget.general(workspace: MockRelay.pilatus)
        var back: [String?] = []
        _ = try box.enqueueAnswer(to: "m_q", feed: .object([:]), answer: "a", typed: "a", files: [try picture()], in: target)
        let events = await box.flush(using: relay, route: .init(sendFeed: { _ in throw RelayError.api(status: 409, code: "already_answered", message: "x") }, closed: { back.append($0.typedWords); XCTAssertTrue(box.items.contains { $0.kind == .answer }, "words first, then the item goes") }))
        XCTAssertEqual(back, ["a"]); XCTAssertEqual(events.count, 2); XCTAssertFalse(box.items.contains { $0.kind == .answer })
    }

    func testAnUploadThatHardlyMovesEndsAsNotSent() async throws {
        let box = Outbox(directory: out, phone: "ph_a"), relay = MockRelay(today: true)
        let limit = box.uploadLimit
        XCTAssertEqual(limit(400), .seconds(120)); XCTAssertEqual(limit(25_000_000), .seconds(1000))
        box.uploadLimit = { _ in .milliseconds(50) }
        await relay.holdUploads(true)
        let item = try box.enqueueAnswer(to: "m_q", feed: .object([:]), answer: "a", typed: "a", files: [try picture()], in: .general(workspace: MockRelay.pilatus))
        let events = await box.flush(using: relay, route: .init(sendFeed: { _ in XCTFail("no files, no answer") }))
        XCTAssertEqual(events, [.failed(clientId: item.clientId, status: 0, message: "Could not send this.")])
        XCTAssertNotNil(box.item(clientId: item.clientId)?.failure)
        await relay.holdUploads(false); box.uploadLimit = limit; box.retry(item.clientId)   // the sample relay alone takes longer than 50 ms
        var said = 0
        await box.flush(using: relay, route: .init(sendFeed: { _ in said += 1 }))
        XCTAssertEqual(said, 1)
    }

    // MARK: The disk

    func testAFullPhoneKeepsNothingHalf() async throws {
        let (m, mock) = try await paired(); let (c, target) = try card(m)
        m.outbox.failIndexWrites = true
        do { try await give(m, c, target); XCTFail("it was not saved") } catch { XCTAssertEqual(error as? Outbox.SaveProblem, .notSaved) }
        XCTAssertTrue(m.outbox.items.isEmpty)
        let sent = await files(mock).count + answers(mock).count
        XCTAssertEqual(sent, 0)
        m.outbox.failIndexWrites = false
    }

    func testAnOldOutboxFileIsStillRead() throws {
        try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)
        let old = """
        [{"clientId":"11111111-1111-4111-8111-111111111111","phone":"ph_a","kind":"send","workspace":"ws_a","createdAt":"2026-12-01T10:00:00Z","ticket":"t_aaaaaa","general":false,"text":"Hello","files":[],"attempts":1},
         {"clientId":"22222222-2222-4222-8222-222222222222","phone":"ph_a","kind":"answer","workspace":"ws_a","createdAt":"2026-12-01T10:00:01Z","general":false,"files":[],"questionMessageId":"m_q","answer":"Yes","attempts":0}]
        """
        try Data(old.utf8).write(to: out.appendingPathComponent("outbox.json"))
        let box = Outbox(directory: out, phone: "ph_a")
        XCTAssertEqual(box.items.map(\.text), ["Hello", nil]); XCTAssertEqual(box.items.last?.answer, "Yes")
        XCTAssertTrue(box.items.allSatisfy { $0.isWaiting && $0.joinReady })
        XCTAssertEqual(Outbox.lane(of: box.items[1]), "a|22222222-2222-4222-8222-222222222222")
    }
}
