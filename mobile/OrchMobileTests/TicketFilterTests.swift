import XCTest
@testable import OrchMobile

/// ORCH-6353: the filter of the Tickets page stays, hidden workspaces are not on it, and its search still finds them.
@MainActor
final class TicketFilterTests: XCTestCase {
    private let pilatus = MockRelay.pilatus, reports = MockRelay.reports
    private static let kept = [TicketFilter.defaultsKey, NeedsRead.defaultsKey, HiddenWorkspaces.defaultsKey, TicketTabRules.defaultsKey, AppModel.readAllKey, ReadMarks.key]
    private var dir = URL(fileURLWithPath: "/")

    override func setUp() async throws {
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("ticket-filter-\(UUID().uuidString)")
    }
    override func tearDown() async throws {
        ReadMarks.flush()
        for k in Self.kept { UserDefaults.standard.removeObject(forKey: k) }
        try? FileManager.default.removeItem(at: dir)
    }
    private func ready() async -> AppModel {
        let model = AppModel(useMock: true, voiceMode: .scripted, outboxDirectory: dir)
        await model.signIn(address: AppModel.demoAddress, phoneName: "Test phone"); await model.finishSetup(allowNotifications: false)
        await model.refresh()
        return model
    }

    func testWhatEachChoiceKeeps() {
        let shown: Set<String> = ["ws_a", "ws_b"]
        func keeps(_ f: TicketFilter, _ s: Ticket.Status?, needs: Bool = false, _ ws: String = "ws_a") -> Bool { f.keeps(workspace: ws, status: s, needs: needs, shown: shown) }
        XCTAssertTrue(keeps(.init(), .done)); XCTAssertTrue(keeps(.init(), nil))
        for s in [Ticket.Status.needsYou, .review, .working, .waiting, .paused, .backlog] { XCTAssertTrue(keeps(.init(show: .active), s)) }
        XCTAssertFalse(keeps(.init(show: .active), .done))
        XCTAssertEqual(Ticket.Status(ticketStatus: "dropped"), .done, "Won't do is not active")
        XCTAssertFalse(keeps(.init(show: .active), nil), "one the phone let go of is an old finished one")
        XCTAssertTrue(keeps(.init(show: .needs), .needsYou, needs: true)); XCTAssertFalse(keeps(.init(show: .needs), .needsYou), "marked as read: not on Needs you, not here")
        XCTAssertTrue(keeps(.init(workspaces: ["ws_b"]), .working, "ws_b")); XCTAssertFalse(keeps(.init(workspaces: ["ws_b"]), .working))
        XCTAssertTrue(keeps(.init(workspaces: ["ws_b", "ws_a"]), .working), "several")
        XCTAssertTrue(keeps(.init(workspaces: ["ws_gone"]), .working), "only a workspace that is not here any more: every one")
        XCTAssertFalse(keeps(.init(workspaces: ["ws_hidden"]), .working, "ws_hidden"), "hidden stays hidden")
    }

    func testTheWords() {
        let shown: Set<String> = ["a", "b"], name = { (id: String) in id == "a" ? "Pilatus" : "Home" }
        XCTAssertEqual(TicketFilter(show: .active, workspaces: ["a", "b"]).words(shown, name: name), "Active · Pilatus and Home")
        XCTAssertEqual(TicketFilter(workspaces: ["a"]).words(shown, name: name), "Pilatus")
        XCTAssertEqual(TicketFilter(show: .needs).words(shown, name: name), "Needs you")
        XCTAssertEqual(TicketFilter.hides(1, by: "Active"), "The filter Active hides 1 ticket.")
        XCTAssertEqual(TicketFilter.hides(12, by: "Active"), "The filter Active hides 12 tickets.")
        XCTAssertFalse(TicketFilter(workspaces: ["gone"]).isOn(shown))
    }

    func testTheChoiceIsThereAfterARestart() async throws {
        let m = await ready()
        m.ticketFilter.show = .active; m.ticketFilter.toggle(reports)
        let again = await ready()
        XCTAssertEqual(again.ticketFilter, TicketFilter(show: .active, workspaces: [reports]))
        let page = again.ticketPage()
        XCTAssertFalse(page.recent.isEmpty)
        XCTAssertTrue(page.recent.allSatisfy { $0.workspace == reports && $0.status != .done })
        again.ticketFilter.toggle(reports)
        XCTAssertTrue(again.ticketFilter.workspaces.isEmpty)
        let other = try JSONDecoder().decode(TicketFilter.self, from: Data(#"{"show":"mine","workspaces":["ws_a"],"later":1}"#.utf8))
        XCTAssertEqual(other, TicketFilter(workspaces: ["ws_a"]), "a word of a newer app")
        await again.signOut()
        XCTAssertEqual(TicketFilter.load(), TicketFilter())
    }

    func testActiveAndNeedsYouOnTheSampleAndTheFilterCountsBeforeTheLimit() async throws {
        let m = await ready(), all = m.ticketPage()
        XCTAssertTrue(all.recent.contains { $0.status == .done }, "the sample has a finished one")
        m.ticketFilter.show = .active
        XCTAssertEqual(m.ticketPage().recent.map(\.id), all.recent.filter { $0.status != .done }.map(\.id))
        XCTAssertEqual(m.ticketPage(1).recent.count, 1, "the limit counts what passes")
        m.ticketFilter.show = .needs
        XCTAssertEqual(Set(m.ticketPage().recent.map(\.id)), m.needsYou.tickets.intersection(Set(all.recent.map(\.id))))
        XCTAssertFalse(m.ticketPage().recent.isEmpty)
        for w in m.workspaces { m.readAll(w.id) }
        XCTAssertTrue(m.ticketPage().recent.isEmpty, "read: gone from this filter too")
        XCTAssertEqual(m.ticketPage().hiddenByFilter, all.recent.count, "the empty page says how many the filter hides")
        m.ticketFilter = TicketFilter()
        XCTAssertEqual(m.ticketPage().recent.map(\.id), all.recent.map(\.id))
    }

    func testAPinIsFilteredToo() async throws {
        let m = await ready()
        let done = try XCTUnwrap(m.recentTickets().first { $0.status == .done }?.ticket)
        let ws = try XCTUnwrap(m.recentTickets().first { $0.ticket == done }?.workspace)
        m.togglePin(ws, done)
        XCTAssertEqual(m.ticketPage().pins.map(\.ticket), [done])
        m.ticketFilter.show = .active
        XCTAssertTrue(m.ticketPage().pins.isEmpty)
        m.togglePin(ws, done)
    }

    func testAHiddenWorkspaceIsNotOnThePageButItsTicketsAreFoundAndSaySo() async throws {
        let m = await ready()
        let t = try XCTUnwrap(m.recentTickets().first { $0.workspace == pilatus })
        m.hideHere(pilatus)
        XCTAssertFalse(m.ticketPage().recent.contains { $0.workspace == pilatus })
        let hits = ChatBuilder.search(t.displayTitle, m.chatData, rows: m.allChatRooms).chats
        XCTAssertTrue(hits.contains { $0.ticket.workspace == pilatus && $0.ticket.ticket == t.ticket }, "the search of the page")
        XCTAssertTrue(ChatBuilder.search(t.displayTitle, m.searchData, rows: m.chatRooms).chats.isEmpty, "the Workspaces search leaves it out as before")
        XCTAssertEqual(TicketTabRules.line(key: "PIL-1", workspace: WorkspaceSwipeRules.hit("Pilatus")), "PIL-1 · Pilatus · hidden on this phone")
        m.ticketFilter.toggle(pilatus)   // picked before it was hidden: it filters nothing now
        XCTAssertFalse(m.ticketPage().recent.isEmpty)
    }
}
