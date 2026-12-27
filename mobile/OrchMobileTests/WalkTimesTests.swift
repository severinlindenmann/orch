import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6217/ORCH-5929: how long the everyday moments take on a phone after months of use (`MockBig`). Each prints one
/// line "WALK <moment> <ms>" (the middle of 5). The numbers are reported, never asserted (the CI Mac varies); the
/// assertions only prove that the sample is as big as it says.
@MainActor
final class WalkTimesTests: XCTestCase {
    private var window: UIWindow?
    private var dirs: [URL] = []
    private var model: AppModel?

    override func setUp() async throws {
        UserDefaults.standard.set(true, forKey: "mockBig"); UserDefaults.standard.set(1, forKey: "mockLatencyMs")
        UserDefaults.standard.set(false, forKey: AppModel.signedOnlyKey)
    }
    override func tearDown() async throws {
        window?.isHidden = true; window = nil; model = nil
        for k in ["mockBig", "mockLatencyMs", AppModel.signedOnlyKey] { UserDefaults.standard.removeObject(forKey: k) }
        Keychain.delete()
        for d in dirs { try? FileManager.default.removeItem(at: d) }
        dirs = []
    }

    private func loaded(all: Bool) async throws -> AppModel {
        Keychain.save(Credentials(relay: URL(string: "https://relay.test")!, phoneId: "ph_iphone0001", token: "orn_walk", phoneName: "Test"))
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("walk-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true); dirs.append(dir)
        let m = AppModel(useMock: true, outboxDirectory: dir, speechCache: dir.appendingPathComponent("sp"), systemAudioControls: false)
        await m.refresh()
        let pages = all ? 60 : 5
        for _ in 0..<pages where m.hasOlderMessages { await m.loadOlderMessages() }
        model = m
        return m
    }

    private func ms(_ body: () -> Void) -> Double {
        let t = ContinuousClock().measure(body).components
        return Double(t.seconds) * 1000 + Double(t.attoseconds) / 1e15
    }
    private func report(_ name: String, _ values: [Double]) {
        print(String(format: "WALK %@ %.1f", name, values.sorted()[values.count / 2]))
    }
    /// Builds the screen in a window and lays it out: what stands between the tap and its first picture.
    private func firstPicture(_ name: String, _ m: AppModel, _ view: () -> some View) throws {
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        var values: [Double] = []
        for _ in 0..<5 {
            let w = UIWindow(windowScene: scene); w.frame = CGRect(x: 0, y: 0, width: 390, height: 844); window = w
            values.append(ms {
                w.rootViewController = UIHostingController(rootView: AnyView(view().environment(m).environment(HiddenQuestions())))
                w.makeKeyAndVisible(); w.layoutIfNeeded(); CATransaction.flush()
            })
            w.isHidden = true; w.rootViewController = nil
        }
        report(name, values)
    }

    func testTimesOfAUsedPhone() async throws {
        let m = try await loaded(all: false)
        XCTAssertEqual(m.workspaces.count, 6); XCTAssertEqual(m.updates.count, 300); XCTAssertGreaterThanOrEqual(m.messages.count, 500)
        let snapshot = LocalSnapshot(phoneId: "ph_iphone0001", savedAt: Date(), workspaces: m.workspaces, questions: m.questions, questionLog: [:],
                                     messages: Array(m.messages.prefix(LocalSnapshot.messageLimit)), updates: m.updates, answers: [:], messagesNext: nil)
        let data = try JSONEncoder().encode(snapshot)
        print("WALK saved_copy_kb \(data.count / 1024)")
        report("read_saved_copy", (0..<5).map { _ in ms { _ = try? JSONDecoder().decode(LocalSnapshot.self, from: data) } })
        try screens(m, "")
    }

    /// The Tickets list built straight from the tickets is the one the chat rows gave.
    func testRecentTicketsAreTheTicketsOfTheChatRows() async throws {
        let m = try await loaded(all: false)
        let rows = TicketTabRules.recentTickets(m.chatRooms.flatMap(\.tickets).map(\.ticket), pins: [], erased: [:], limit: 400)
        XCTAssertEqual(m.recentTickets(400).map(\.id), rows.map(\.id)); XCTAssertEqual(rows.count, 300)
    }

    /// ORCH-6289: a long chat is drawn near its end only. The jump to its end looks at each row once; with a second id on
    /// every row each redraw built all of them (four times each). A count, so the CI Mac's speed does not matter.
    func testALongChatDoesNotBuildAllItsRowsAgainAndAgain() async throws {
        let m = try await loaded(all: false), id = ConversationID.topic(workspace: MockRelay.pilatus, ticket: MockBig.longChat)
        let rows = m.conversationItems(id).count
        XCTAssertTrue(ConversationRules.laysOutLazily(rows: rows))
        PerfCount.reset()
        try firstPicture("long_chat_rows", m) { NavigationStack { ConversationView(id: id) } }   // opens it 5 times
        XCTAssertGreaterThan(PerfCount.value(.chatRow), 0); XCTAssertLessThan(PerfCount.value(.chatRow) / 5, 2 * rows)
    }

    func testTimesWithEveryMessageLoaded() async throws {
        let m = try await loaded(all: true)
        XCTAssertGreaterThanOrEqual(m.messages.count, MockBig.messageCount)   // and the updates, which are listed as texts too
        try screens(m, "_5000")
    }

    private func screens(_ m: AppModel, _ suffix: String) throws {
        try firstPicture("needs_you" + suffix, m) { NeedsYouView() }
        try firstPicture("tickets" + suffix, m) { TicketsView() }
        try firstPicture("workspaces" + suffix, m) { ChatsListView() }
        try firstPicture("ticket" + suffix, m) { NavigationStack { ConversationView(id: .topic(workspace: MockRelay.pilatus, ticket: MockBig.filesTicket)) } }
        try firstPicture("long_chat" + suffix, m) { NavigationStack { ConversationView(id: .topic(workspace: MockRelay.pilatus, ticket: MockBig.longChat)) } }
        // the longest the search can take: a word that is in most messages
        for (name, q) in [("search_common_word", "the"), ("search_one_title", "opening hours")] {
            report(name + suffix, (0..<5).map { _ in ms { _ = ChatBuilder.search(q, m.chatData, rows: m.chatRooms) } })
            print("WALK \(name)_hits\(suffix) \(ChatBuilder.search(q, m.chatData, rows: m.chatRooms).messages.count)")
        }
    }
}
