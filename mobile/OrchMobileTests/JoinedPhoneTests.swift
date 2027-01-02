import XCTest
@testable import OrchMobile

/// Where Read all and Hide (ORCH-6215), General chat (ORCH-6216) and the walk through the app (ORCH-6217) meet: what no
/// one of them could show alone.
@MainActor
final class JoinedPhoneTests: XCTestCase {
    private let pilatus = "ws_pilatus001", reports = "ws_reports001"
    private static let kept = [HiddenWorkspaces.defaultsKey, AppModel.readAllKey, NeedsRead.defaultsKey, ReadMarks.key, "v2ReadSent"]
    private var dir = URL(fileURLWithPath: "/")

    override func setUp() async throws {
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("joined-\(UUID().uuidString)")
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
    private func general(_ n: Int, _ ws: String, daysAgo: Double = 0, text: String? = nil) -> PhoneMessage {
        PhoneMessage(message: TextMessage(id: "m_joined" + String(format: "%08d", n), from: ws, to: "phones", type: "text",
                                          createdAt: SharedISO.iso.string(from: Date().addingTimeInterval(-daysAgo * 86_400)), ticket: nil,
                                          body: TextBody(text: text ?? "lantern \(n)", general: true)), workspaceName: "A")
    }

    /// Tickets reads its list straight from the tickets since the walk: a hidden workspace must not come back that way,
    /// and its General chat is hidden with it, in the list and in the search.
    func testAHiddenWorkspaceHidesItsGeneralChatAndItsTicketsDownToTheOldest() async {
        let m = await ready()
        m.testMerge([general(1, pilatus), general(2, reports)])
        func found() -> [ChatRoute] { ChatBuilder.search("lantern", m.searchData, rows: m.chatRooms).messages.map(\.route) }
        XCTAssertEqual(Set(found()), [.general(pilatus), .general(reports)])
        XCTAssertTrue(m.recentTickets(1000).contains { $0.workspace == pilatus })
        m.hideHere(pilatus)
        XCTAssertFalse(m.recentTickets(1000).contains { $0.workspace == pilatus }, "however far the list goes on")
        XCTAssertEqual(found(), [.general(reports)])
        XCTAssertEqual(m.workspaceSummaries.filter { $0.id == pilatus }.count, 0)
        m.showHere(pilatus)
        XCTAssertEqual(Set(found()), [.general(pilatus), .general(reports)], "Show brings all of it back")
    }

    /// Read all counts General whole: also what stands above the part that is drawn, and what the archive would take.
    func testReadAllReadsGeneralWholeAndTheChatStays() async throws {
        let m = await ready(), chat = ConversationID.general(workspace: pilatus)
        m.testMerge((0..<200).map { general($0, pilatus, daysAgo: 10 - Double($0) / 25) })
        XCTAssertGreaterThanOrEqual(m.unread(chat), 200)
        let before = m.unread(chat)
        func slice() -> GeneralWindow.Slice {
            GeneralWindow().slice(m.conversationItems(chat), chat: ReadState.key(chat), days: 3, today: ChatDay.key(for: Date()), now: Date(), openQuestions: [], read: m.readState)
        }
        XCTAssertEqual(slice().archived, 0, "nothing unread is archived")
        XCTAssertTrue(m.readAll(pilatus))
        XCTAssertEqual(m.unread(chat), 0)
        let summary = try XCTUnwrap(m.workspaceSummaries.first { $0.id == pilatus })
        XCTAssertEqual(summary.general.unread, 0); XCTAssertEqual(summary.unread, 0, "the number on the workspace")
        XCTAssertFalse(m.split(summary).archived.contains { $0.id == chat }, "the chat itself is never archived")
        XCTAssertGreaterThan(slice().archived, 100, "read, and older than three days: behind Older messages the next time it opens")
        m.undoReadAll()
        XCTAssertEqual(m.unread(chat), before); XCTAssertEqual(slice().archived, 0)
    }

    /// The walk lets an empty chat say nothing while earlier messages load. General with only archived ones loads nothing
    /// more, so it must say so and not stay blank.
    func testAGeneralChatWithOnlyArchivedMessagesIsNotBlank() {
        func waits(archived: Int, hole: Bool = false) -> Bool {
            let loads = ConversationRules.generalLoadsOlder(hasOlder: true, failed: false, moreHere: false, archived: archived, hole: hole)
            return ConversationRules.emptyWaits(general: true, loadsOlder: loads, hasOlder: true, failed: false)
        }
        XCTAssertFalse(waits(archived: 12), "\"Nothing in the last 3 days\" shows")
        XCTAssertTrue(waits(archived: 0), "its messages are still on their way")
        XCTAssertTrue(waits(archived: 12, hole: true))
        XCTAssertTrue(ConversationRules.emptyWaits(general: false, loadsOlder: false, hasOlder: true, failed: false), "a ticket's chat as before")
        XCTAssertFalse(ConversationRules.emptyWaits(general: false, loadsOlder: false, hasOlder: true, failed: true))
    }

    /// A found message opens the chat it is in. Archived, it is not in the running chat: its day opens.
    func testAFoundArchivedMessageOpensItsDay() {
        var d = ChatData()
        d.workspaces = [Workspace(id: "ws_a", name: "A", description: nil, tags: [], online: true, lastSeen: nil, openQuestions: 0)]
        let now = Date(), old = general(1, "ws_a", daysAgo: 5), new = general(2, "ws_a", daysAgo: 1)
        d.messages = [new, old]
        let cutoff = GeneralArchive.cutoff(days: 3, now: now)
        XCTAssertEqual(ChatBuilder.search("lantern", d, rows: [], generalCutoff: cutoff).messages.map(\.route),
                       [.general("ws_a"), .generalDay("ws_a", day: ChatDay.key(of: ConvItem(id: old.id, at: old.message.createdAt, side: .them)))])
        XCTAssertEqual(ChatBuilder.search("lantern", d, rows: []).messages.map(\.route), [.general("ws_a"), .general("ws_a")], "archive off")
    }

    /// The window of General grows over the length from which a chat is laid out lazily (one view per row, the walk):
    /// the row that was first is still there to keep the place.
    func testAGrowingGeneralChatKeepsItsPlacePastTheLazyLimit() {
        let now = SharedISO.iso.date(from: "2026-11-20T12:00:00Z")!, w = GeneralWindow()
        let items = (0..<400).map { ConvItem(id: "i\($0)", at: SharedISO.iso.string(from: now.addingTimeInterval(Double($0 - 400) * 60)), side: .them, text: "\($0)") }
        func slice() -> GeneralWindow.Slice { w.slice(items, chat: "g:ws_a", days: 0, today: "2026-11-20", now: now, openQuestions: [], read: ReadState(seen: [:])) }
        var s = slice(), lazy = false
        XCTAssertFalse(ConversationRules.laysOutLazily(rows: s.items.count))
        while s.more {
            let first = s.items.first?.rowID
            XCTAssertEqual(w.grow(), first); s = slice()
            XCTAssertTrue(s.items.contains { $0.rowID == first }, "the row to come back to")
            lazy = lazy || ConversationRules.laysOutLazily(rows: s.items.count)
        }
        XCTAssertTrue(lazy); XCTAssertEqual(s.items.map(\.id), items.map(\.id))
    }

    func testLabelsAreNotShouted() {
        XCTAssertEqual(["result", "failure", "stopped"].compactMap(ChatBuilder.label(forKind:)).map(ChatBuilder.shownLabel), ["Result", "Did not work", "Stopped"])
    }

    /// The arrow to the newest message stayed at the end of a long General chat: "at the end" is said again at every step
    /// near the end, and a scroll through old messages says nothing.
    func testTheEndIsMeasuredOnlyNearIt() {
        typealias R = ConversationRules
        XCTAssertEqual(R.nearEnd(22_000), R.nearEnd(500), "far is one value")
        XCTAssertTrue(R.leftEnd(R.nearEnd(500)), "far still counts as left")
        XCTAssertNotEqual(R.nearEnd(-140), R.nearEnd(-84), "each step near the end is told")
        XCTAssertTrue(R.reachedEnd(R.nearEnd(-140.4)))
        for d: CGFloat in [-200, 0, 24, 25, 96, 97, 5_000] {
            XCTAssertEqual(R.reachedEnd(R.nearEnd(d)), R.reachedEnd(d)); XCTAssertEqual(R.leftEnd(R.nearEnd(d)), R.leftEnd(d))
        }
    }

    /// SwiftUI drops an inner value that equals the outer one: the sheet's way to open a link must differ from its tab's.
    func testALinkInASheetIsNotTheTabsOwn() {
        let tab = OpenRoute(tab: .chats) { _ in }, sheet = OpenRoute(tab: .chats, inSheet: true) { _ in }
        XCTAssertNotEqual(tab, sheet)
        XCTAssertEqual(tab, OpenRoute(tab: .chats) { _ in }, "a new closure of the same stack redraws nothing")
    }
}
