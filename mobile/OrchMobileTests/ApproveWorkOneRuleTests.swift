import XCTest
@testable import OrchMobile

/// ORCH-3696 (owner pick 2): one rule for every approve action on the phone. The phone asks for no Face ID, so an
/// old allow question, a command card (Allow once, Always), a feed request and a "Run it now" card all send on the
/// tap, the same way. Before, only the old allow question asked, so the protection depended on the message format.
@MainActor
final class ApproveWorkOneRuleTests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatOutbox", "chatRead", "v2ReadSent", "v2ClientIds", "v2KeptCommands", "mockFail", "mockReviewStack"]

    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("approve-" + UUID().uuidString)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }

    private func paired() async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.openSampleInvite(); await m.connect(phoneName: "T"); await m.finishSetup(allowNotifications: false)
        return (m, try XCTUnwrap(m.mock))
    }

    /// The app asks no Face ID at all: no usage text in its Info.plist (a test host without it reads nil too).
    func testTheAppHasNoFaceIDPrompt() {
        XCTAssertNil(Bundle.main.object(forInfoDictionaryKey: "NSFaceIDUsageDescription"))
    }

    /// Old format: an allow question's Allow goes in the outbox on the tap (the mock refuses it, so it stays there).
    func testAnOldAllowQuestionSendsOnTheTap() async throws {
        UserDefaults.standard.set(true, forKey: "mockFail")
        let (m, _) = try await paired()
        let q = MockRelay.allowQuestion
        XCTAssertTrue(q.isAllow)
        await m.answer(q, with: q.message.body.options[0])
        XCTAssertTrue(m.outbox.items.contains { $0.kind == .answer && $0.questionMessageId == q.id })
        XCTAssertNotEqual(m.announcement, "Not sent. Confirm it is you to allow this.")
    }

    /// New format: Allow once and Always on a command card, and a feed request answer, send on the tap.
    func testCommandCardsAndRequestsSendOnTheTap() async throws {
        let (m, mock) = try await paired()
        await mock.seedV2(MockV2.seed() + [MockV2.request()])
        await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        let req = try XCTUnwrap(m.v2.requests[MockV2.requestId])
        await m.answerRequest(req, option: req.options[0])
        let card = try XCTUnwrap(m.v2.commands[MockV2.commandId])
        await m.decide(card, choice: "allow_once")
        let sent = await mock.feedSent
        XCTAssertEqual(sent.map { $0["subtype"]?.string }, ["answer", "decision"])
        XCTAssertEqual(V2Words.label(try XCTUnwrap(m.v2.commands[MockV2.commandId])), "Allowed on the phone · from the relay")
    }

    /// A review card of kind run that runs here: "Run it now" goes in the outbox on the swipe.
    func testRunItNowSendsOnTheSwipe() async throws {
        UserDefaults.standard.set(true, forKey: "mockReviewStack"); UserDefaults.standard.set(true, forKey: "mockFail")
        let (m, _) = try await paired()
        let q = try XCTUnwrap(MockReviewStack.questions.first { $0.message.body.card?.kind == .run && $0.message.body.card?.run?.runsHere == true })
        let item = try XCTUnwrap(ReviewStackRules.item(for: q))
        let v = try XCTUnwrap(ReviewStackRules.verdict(item, .ok))
        try await m.submitVerdict(item, v)
        XCTAssertTrue(m.outbox.items.contains { $0.questionMessageId == q.id && $0.verdict?.verdict == .ok })
    }
}
