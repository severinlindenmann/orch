import SwiftUI
import XCTest
@testable import OrchMobile

/// The second phone bundle of 26 Dec: who a waiting ticket waits for (ORCH-6276), Looks good on videos and sounds
/// (ORCH-6277), files with an answer in own words (ORCH-6291).
@MainActor
final class PhoneBundle2Tests: XCTestCase {
    private var dir: URL!
    private var savedKeyStore = PhoneKey.store
    private let keys = ["chatRead", "v2ReadSent", "v2ClientIds", "v2Choices", "v2KeptCommands"]
    override func setUp() async throws {
        Keychain.delete(); dir = FileManager.default.temporaryDirectory.appendingPathComponent("bundle2-" + UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        savedKeyStore = PhoneKey.store; PhoneKey.store = .memory()
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    override func tearDown() async throws {
        Keychain.delete(); try? FileManager.default.removeItem(at: dir); PhoneKey.store = savedKeyStore
        for k in keys { UserDefaults.standard.removeObject(forKey: k) }
    }
    private func paired(_ items: [PhoneItem]) async throws -> (AppModel, MockRelay) {
        let m = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir.appendingPathComponent("out"),
                         speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        m.openSampleInvite(); await m.connect(phoneName: "T"); await m.finishSetup(allowNotifications: false)
        let mock = try XCTUnwrap(m.mock)
        await mock.seedV2(items); await mock.setFeedOn(true)
        m.feedState = nil; m.feedCursor = nil; m.v2Missing = false
        await m.refresh()
        return (m, mock)
    }

    // MARK: ORCH-6276

    private func waiting(_ t: String) -> TicketUpdate {
        TicketUpdate(id: "m_" + t, workspace: "ws_a", workspaceName: "A", ticket: t, kind: "note", title: "T", text: "x", replyTo: nil,
                     at: "2026-12-26T10:00:00Z", ticketView: TicketSnapshot(title: "T", status: "waiting", running: false))
    }

    func testOnlyATicketThatAsksSaysNeedsYourOK() {
        let t = TicketBuilder.build(updates: [waiting("t_asks"), waiting("t_time")], questions: [], answers: [:], asking: ["ws_a|t_asks"])
        let byId = Dictionary(uniqueKeysWithValues: t.map { ($0.ticket!, $0) })
        XCTAssertEqual(byId["t_asks"]!.status, .needsYou); XCTAssertEqual(TopicStatus(byId["t_asks"]!).label, "Needs your OK")
        XCTAssertEqual(byId["t_time"]!.status, .waiting); XCTAssertEqual(TopicStatus(byId["t_time"]!).label, "Waiting")
        XCTAssertEqual(byId["t_time"]!.stateLine, "Waiting")
        XCTAssertEqual(WorkspaceChatsRules.status(TopicSummary(id: .topic(workspace: "ws_a", ticket: "t_time"), title: "T", key: "A-1", status: .waiting,
                                                              lastLine: "", lastAt: nil, unread: 0, isStarting: false, ticket: byId["t_time"])),
                       .init(key: "A-1", words: "Waiting", tone: .muted))
    }

    func testAQuestionOnThePhoneAsksUntilItIsAnswered() {
        let q = MockRelayTestsFixtures.question
        let u = TicketUpdate(id: "m_q", workspace: q.message.from, workspaceName: "W", ticket: q.message.ticket!, kind: "note", title: "T", text: "",
                             replyTo: nil, at: "2020-01-01T00:00:00Z", ticketView: TicketSnapshot(title: "T", status: "waiting", running: false))
        XCTAssertEqual(TicketBuilder.build(updates: [u], questions: [q], answers: [:]).map(\.status), [.needsYou])
        XCTAssertEqual(TicketBuilder.build(updates: [u], questions: [q], answers: [q.id: "DATE"]).map(\.status), [.waiting])
        XCTAssertNil(ConversationRules.headerStatus(.waiting, openQuestions: 0, reviewBar: false, answered: true), "old news right after the answer")
        XCTAssertEqual(ConversationRules.headerStatus(.waiting, openQuestions: 0, reviewBar: false), .waiting)
    }

    func testAFeedQuestionAsksUntilThisPhoneAnswered() throws {
        let card = RequestCard(message: V2Message(MockV2.ticketQuestion())!)
        let known: Set<String> = [card.owner], ticket = try XCTUnwrap(card.message.ticketId)
        func asking(_ answered: Set<String>, known: Set<String>) -> Set<String> {
            TicketBuilder.asking(requests: [card], commands: [], answered: answered, known: known)
        }
        XCTAssertEqual(asking([], known: known), [card.owner + "|" + ticket])
        XCTAssertTrue(asking([card.id], known: known).isEmpty)
        XCTAssertTrue(asking([], known: []).isEmpty, "a workspace that is not on this phone")
    }

    func testASearchHitThatWaitsDoesNotClaimAQuestion() {
        let hit = FoundTicket(workspace: "ws_a", ticket: "t_found1", key: "A-2", title: "T", status: "waiting", at: "2026-12-26T10:00:00Z")
        XCTAssertEqual(TicketFindRules.state(hit), "Waiting")
    }

    // MARK: ORCH-6277

    func testLooksGoodOnlyWhereSomethingWasSeen() {
        let url = URL(fileURLWithPath: "/tmp/a.mp4")
        XCTAssertTrue(ArtifactSurfaceContent.quickLook(url).canApprove, "a video or a sound")
        XCTAssertTrue(ArtifactSurfaceContent.webVideo(url).canApprove)
        XCTAssertTrue(ArtifactSurfaceContent.text("x", name: "a.txt").canApprove)
        XCTAssertFalse(ArtifactSurfaceContent.shareOnly(url, name: "a.zip", size: 1).canApprove)
        XCTAssertFalse(ArtifactSurfaceContent.link(URL(string: "https://example.com")!).canApprove)
    }

    // MARK: ORCH-6291

    func testTheAnswerNamesItsFiles() {
        XCTAssertEqual(AnswerFiles.words("The blue one", names: []), "The blue one")
        XCTAssertEqual(AnswerFiles.words("The blue one", names: ["pot.jpg", "plan.pdf"]), "The blue one\nSee pot.jpg, plan.pdf")
        XCTAssertEqual(AnswerFiles.words("", names: ["pot.jpg"]), "See pot.jpg", "a picture alone is an answer")
        let long = AnswerFiles.words(String(repeating: "ä", count: 3000), names: (0..<10).map { String(repeating: "n", count: 200) + "\($0)" })
        XCTAssertLessThanOrEqual(long.unicodeScalars.count, 2000); XCTAssertTrue(long.contains("\nSee nnn"))
    }

    private func picture() throws -> DraftFile {
        let url = dir.appendingPathComponent("pot.jpg"); try Data(repeating: 7, count: 400).write(to: url)
        return DraftFile(url: url, kind: .image, name: "pot.jpg", mime: "image/jpeg")
    }

    func testTheFileIsOnTheServerBeforeTheAnswerGoes() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        let target = SendTarget.topic(workspace: c.owner, ticket: try XCTUnwrap(c.message.ticketId))
        let item = try await m.send(MessageDraft(files: [try picture()]), to: target)
        let there = await m.arrived(item.clientId)
        XCTAssertEqual(there, true)
        let requests = await mock.requests
        let file = try XCTUnwrap(requests.last { $0.attachments != nil })
        XCTAssertEqual(file.ticket, c.message.ticketId); XCTAssertEqual(file.attachments?.map(\.name), ["pot.jpg"])
        XCTAssertNil(file.text, "no words: a workspace would take them as the answer")
        await m.answerRequest(c, option: .own(AnswerFiles.words("The blue one", names: ["pot.jpg"])))
        let sent = await mock.feedSent
        XCTAssertEqual(sent.last?["answer"]?["text"]?.string, "The blue one\nSee pot.jpg")
    }

    func testARefusedFileHoldsTheAnswerAndIsTriedAgain() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        let target = SendTarget.topic(workspace: c.owner, ticket: try XCTUnwrap(c.message.ticketId))
        await mock.queueSendFailures([403, 403])
        let item = try await m.send(MessageDraft(files: [try picture()]), to: target)
        let first = await m.arrived(item.clientId)
        XCTAssertEqual(first, false)
        let again = await m.arrived(item.clientId)
        XCTAssertEqual(again, true, "Send again takes the same file, never a second copy")
        let files = await mock.requests.filter { $0.attachments != nil }
        XCTAssertEqual(files.count, 1)
    }

    func testAFileThePersonDroppedIsForgotten() async throws {
        let (m, mock) = try await paired([MockV2.ticketQuestion()])
        let c = try XCTUnwrap(m.v2.requests[MockV2.ticketQuestionId])
        await mock.queueSendFailures([403])
        let item = try await m.send(MessageDraft(files: [try picture()]), to: .topic(workspace: c.owner, ticket: try XCTUnwrap(c.message.ticketId)))
        m.discardSend(item.clientId)
        let there = await m.arrived(item.clientId)
        XCTAssertNil(there)
    }
}
