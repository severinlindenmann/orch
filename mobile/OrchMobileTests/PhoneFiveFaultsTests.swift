import XCTest
import SwiftUI
@testable import OrchMobile

/// ORCH-6358: five faults the walk of ORCH-6354 found on the phone. The row under a question (fault 4) is measured on the
/// screen in PhoneFiveFaultsUITests.
@MainActor final class PhoneFiveFaultsTests: XCTestCase {
    private let ws = "ws_a", t = "t_fish"
    private var chat: ConversationID { .topic(workspace: ws, ticket: t) }

    private func review(_ id: String = "m_r1", at: String = "2026-12-27T08:00:00Z") -> Question {
        Question(message: QuestionMessage(schema: "orch.msg/1", id: id, from: ws, to: "phones", type: "question", createdAt: at, ticket: t,
            body: QuestionBody(questionId: "review-1", title: "Fish", text: "Is this done?", options: ["accept", "changes"], recommended: nil, review: true)),
            workspaceName: "A")
    }
    private func mine(_ text: String, at: String) -> PhoneMessage {
        PhoneMessage(message: TextMessage(id: "m_own", from: "ph_1", to: ws, type: "text", createdAt: at, ticket: t, body: TextBody(text: text)), workspaceName: "A")
    }
    private func date(_ s: String) -> Date { ISO8601DateFormatter().date(from: s)! }
    private func queued(_ answer: String) -> OutboxItem {
        OutboxItem(clientId: "c1", phone: "ph_1", kind: .answer, workspace: ws, createdAt: "2026-12-27T08:05:00Z", questionMessageId: "m_r1", answer: answer)
    }

    // MARK: 1 · Accept and a change request leave a trace

    func testAcceptIsOneQuietLineWithItsTime() throws {
        let d = ConversationInputs(questions: [review()], answers: ["m_r1": "accept"], reviewedAt: ["m_r1": date("2026-12-27T08:05:00Z")])
        let items = ConversationBuilder.items(chat, d)
        XCTAssertEqual(items.map(\.text), ["You accepted this"])
        let line = try XCTUnwrap(items.first)
        XCTAssertEqual(line.kind, .accepted); XCTAssertEqual(line.side, .me)
        XCTAssertEqual(ShellTime.date(line.at), date("2026-12-27T08:05:00Z"))
        XCTAssertNil(line.receipt, "a line, no bubble with ticks")
        XCTAssertTrue(ConversationBuilder.items(.general(workspace: ws), d).isEmpty)
        XCTAssertTrue(ConversationBuilder.items(.topic(workspace: ws, ticket: "t_other"), d).isEmpty)
    }

    func testAChangeRequestIsMyMessageAndStandsThereOnce() {
        var d = ConversationInputs(questions: [review()], answers: ["m_r1": "Make the heading blue"], reviewedAt: ["m_r1": date("2026-12-27T08:05:00Z")])
        let own = ConversationBuilder.items(chat, d)
        XCTAssertEqual(own.map(\.text), ["Make the heading blue"])
        XCTAssertEqual(own.first?.side, .me); XCTAssertEqual(own.first?.kind, .message)
        d.messages = [mine("Make the heading blue", at: "2026-12-27T08:05:01Z")]
        XCTAssertEqual(ConversationBuilder.items(chat, d).map(\.id), ["m_own"], "the workspace wrote it into the chat: once")
        d.messages = [mine("Make the heading blue", at: "2026-12-27T07:00:00Z")]
        XCTAssertEqual(ConversationBuilder.items(chat, d).count, 2, "said before the review: another message")
    }

    func testOnlyThisPhonesOwnAnswerShows() {
        var d = ConversationInputs(questions: [review()])
        XCTAssertTrue(ConversationBuilder.items(chat, d).isEmpty, "open")
        d.answers = ["m_r1": "accept"]
        XCTAssertTrue(ConversationBuilder.items(chat, d).isEmpty, "answered on another device: this phone does not say You")
        d.answers = [:]; d.outbox = [queued("Make it blue")]
        XCTAssertEqual(ConversationBuilder.items(chat, d).first?.receipt, .queued, "waits for the connection")
        d.outbox = [queued("accept")]
        XCTAssertTrue(ConversationBuilder.items(chat, d).isEmpty, "not accepted before the relay has it")
        var refused = queued("Make it blue"); refused.failure = "no"; d.outbox = [refused]
        XCTAssertTrue(ConversationBuilder.items(chat, d).isEmpty, "the review bar says it and offers Try again")
    }

    func testTheTraceNeverStandsAboveItsReview() {
        // the computer's clock is ahead of the phone's
        let d = ConversationInputs(questions: [review(at: "2026-12-27T08:10:00Z")], answers: ["m_r1": "accept"], reviewedAt: ["m_r1": date("2026-12-27T08:05:00Z")])
        XCTAssertEqual(ConversationBuilder.items(chat, d).first.flatMap { ShellTime.date($0.at) }, date("2026-12-27T08:10:00Z"))
    }

    func testTheTimeOfAnAnswerIsKeptAndAnOlderFileStillOpens() throws {
        var s = LocalSnapshot(phoneId: "ph_1", savedAt: date("2026-12-27T08:06:00Z"), workspaces: [], questions: [], questionLog: ["m_r1": review()],
                              messages: [], updates: [], answers: ["m_r1": "accept"])
        s.reviewedAt = ["m_r1": date("2026-12-27T08:05:00Z")]
        let data = try JSONEncoder().encode(s)
        XCTAssertEqual(try JSONDecoder().decode(LocalSnapshot.self, from: data).reviewedAt, s.reviewedAt)
        var old = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any]); old["reviewedAt"] = nil
        XCTAssertNil(try JSONDecoder().decode(LocalSnapshot.self, from: JSONSerialization.data(withJSONObject: old)).reviewedAt)
    }

    /// The whole way on the demo relay: Accept, close the app, open it again without a network.
    func testTheTraceIsStillThereAfterARestart() async throws {
        UserDefaults.standard.set(true, forKey: "mockReview"); defer { UserDefaults.standard.removeObject(forKey: "mockReview") }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("five-\(UUID().uuidString)").appendingPathComponent("outbox")
        let name = "five-\(UUID().uuidString)", defaults = try XCTUnwrap(UserDefaults(suiteName: name))
        defaults.set(true, forKey: AppModel.installedMarkerKey); defaults.set(false, forKey: AppModel.signedOnlyKey)
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_five", phoneName: "Test"))
        defer { Keychain.delete(); defaults.removePersistentDomain(forName: name); try? FileManager.default.removeItem(at: dir.deletingLastPathComponent()) }
        func model(mock: Bool) -> AppModel {
            AppModel(useMock: mock, session: StubProtocol.session(), voiceMode: .scripted, outboxDirectory: dir,
                     speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false, defaults: defaults)
        }
        let fish = ConversationID.topic(workspace: MockRelay.pilatus, ticket: MockRelay.reviewTicketId)
        func lines(_ m: AppModel) -> [String] { m.conversationItems(fish).filter { $0.kind == .accepted }.map(\.text) }
        let m = model(mock: true)
        await m.refresh()
        XCTAssertEqual(lines(m), [])
        await m.answer(try XCTUnwrap(m.questions.first { $0.isReview }), with: "accept")
        XCTAssertEqual(lines(m), ["You accepted this"])
        await m.refresh()
        XCTAssertEqual(lines(m), ["You accepted this"], "once, also after the lists were read again")
        m.persistSnapshotNow(); LocalSnapshotStore.flush(at: LocalSnapshotStore.url(besideOutbox: dir))
        let again = model(mock: false)
        await again.restored()
        XCTAssertEqual(lines(again), ["You accepted this"])
    }

    // MARK: 2 · Every word, any order

    private func found(_ query: String, title: String = "Reply to the customer in Bern: first draft") -> Int {
        let w = Workspace(id: ws, name: "Zürich Sales", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)
        let row = TicketRow(ticket: Ticket(id: "ws_a|t_fish", workspace: ws, workspaceName: "A", ticket: t, title: title, text: "", status: .working,
                                           kind: "working", at: "2026-12-27T08:00:00Z", question: nil), unread: 0)
        let room = RoomRow(workspace: w, lastLine: "", lastAt: nil, unread: 0, openQuestions: 0, tickets: [row])
        return ChatBuilder.search(query, ChatData(workspaces: [w]), rows: [room]).chats.count
    }
    func testSearchFindsAllWordsInAnyOrder() {
        for q in ["customer bern", "bern customer", "  BERN   reply ", "cust ber"] { XCTAssertEqual(found(q), 1, q) }
        XCTAssertEqual(found("customer basel"), 0, "every word must be there")
        XCTAssertEqual(found("uberblick", title: "Überblick für Bern"), 1); XCTAssertEqual(found("ÜBERBLICK bern", title: "Bern: Uberblick"), 1)
        XCTAssertEqual(found("  "), 0)
        XCTAssertTrue(ChatDay.matches("Reply to the customer in Bern", "bern customer"))
        XCTAssertTrue(ChatDay.matches("anything", " "), "Older messages: nothing typed shows all")
    }

    // MARK: 3 · The largest letters break no word

    private func height(_ view: some View, width: CGFloat, _ size: DynamicTypeSize = .accessibility5) -> CGFloat {
        UIHostingController(rootView: view.environment(\.dynamicTypeSize, size)).sizeThatFits(in: CGSize(width: width, height: .greatestFiniteMagnitude)).height
    }
    func testTheTitleStaysOnOneLine() {
        let one = height(Text("W").themeFont(34, .bold), width: 358)
        XCTAssertGreaterThan(height(Text("Workspaces").themeFont(34, .bold), width: 358), one * 1.5, "without the rule it takes two lines")
        XCTAssertLessThanOrEqual(height(ScreenTitle("Workspaces"), width: 358), one + 1)
    }
    func testATileIsAsWideAsItsLongestWord() {
        func width(_ v: some View) -> CGFloat {
            UIHostingController(rootView: v.fixedSize(horizontal: true, vertical: false).environment(\.dynamicTypeSize, .accessibility5))
                .sizeThatFits(in: CGSize(width: 2000, height: 2000)).width
        }
        XCTAssertGreaterThanOrEqual(width(WholeWords(text: "Pilatus Workspace", size: 13)), width(Text("Workspace").themeFont(13, .semibold)) - 1)
        XCTAssertEqual(LargeLetters.lines("Pilatus Workspace"), 2)
        XCTAssertEqual(LargeLetters.lines("Reports"), 1)
        XCTAssertEqual(LargeLetters.lines("Donaudampfschifffahrt AG"), 1, "one long word gets smaller, on one line")
    }

    // MARK: 5 · One heading style

    func testNoHeadingOfSettingsShouts() throws {
        let file = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("OrchMobile/Views/SettingsView.swift")
        let source = try String(contentsOf: file, encoding: .utf8)
        let heads = source.matches(of: /(?:section\(|Eyebrow\(text: )"([^"]+)"/).map { String($0.1) }
        XCTAssertGreaterThan(heads.count, 8)
        for h in heads { XCTAssertNotEqual(h, h.uppercased(), "docs/wording.md: sentence case") }
    }
}
