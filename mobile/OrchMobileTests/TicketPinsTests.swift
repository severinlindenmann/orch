import XCTest
@testable import OrchMobile

/// The Tickets tab (ORCH-5923): which tickets are recent, and the pins kept on this phone.
final class TicketPinsTests: XCTestCase {
    private func ticket(_ t: String?, at: String, ws: String = "ws_pilatus001") -> Ticket {
        Ticket(id: "\(ws)|\(t ?? "general")|\(at)", workspace: ws, workspaceName: "Pilatus", ticket: t, title: t ?? "General",
               text: "", status: .working, kind: "note", at: at, question: nil, key: nil, view: nil)
    }

    func testRecentIsNewestFirstWithoutPinnedDeletedOrChats() {
        let all = [ticket("t_old", at: "2026-12-01T00:00:00Z"), ticket("t_new", at: "2026-12-20T00:00:00Z"),
                   ticket("t_pin", at: "2026-12-24T00:00:00Z"), ticket("t_gone", at: "2026-12-10T00:00:00Z"),
                   ticket(nil, at: "2026-12-25T00:00:00Z"), ticket("t_new", at: "2026-12-19T00:00:00Z")]
        let pins = [PinnedTicket(workspace: "ws_pilatus001", ticket: "t_pin", key: nil, title: "Pinned one")]
        let erased = [ReadState.ticketKey("ws_pilatus001", "t_gone"): "2026-12-11T00:00:00Z"]
        XCTAssertEqual(TicketTabRules.recentTickets(all, pins: pins, erased: erased).map(\.ticket), ["t_new", "t_old"])
    }

    func testRecentStartsWithOneStep() {
        let all = (10..<50).map { ticket("t_\($0)", at: "2026-12-01T00:00:\($0)Z") }
        let recent = TicketTabRules.recentTickets(all, pins: [], erased: [:])
        XCTAssertEqual(recent.count, TicketTabRules.recentStep)
        XCTAssertEqual(recent.first?.ticket, "t_49")
    }

    func testPinsAreKeptAndAnEmptyListLeavesNothing() throws {
        let name = "ticket-pins-tests"
        let d = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        let pins = [PinnedTicket(workspace: "ws_pilatus001", ticket: "t_pin", key: "PIL-3", title: "Flower order")]
        TicketTabRules.save(pins, d)
        XCTAssertEqual(TicketTabRules.load(d), pins)
        TicketTabRules.save([], d)
        XCTAssertNil(d.data(forKey: TicketTabRules.defaultsKey))
    }

    func testTheLineUnderATitle() {
        XCTAssertEqual(TicketTabRules.line(key: "PIL-31", workspace: "Pilatus", state: "Working on it"), "PIL-31 · Pilatus · Working on it")
        XCTAssertEqual(TicketTabRules.line(key: nil, workspace: "Pilatus", state: ""), "Pilatus")
    }

    func testAFinishedTicketSaysOnlyHowItEnded() {
        var t = ticket("t_done", at: "2026-12-01T00:00:00Z")
        XCTAssertEqual(TicketTabRules.state(t), "Working on it")
        t = Ticket(id: t.id, workspace: t.workspace, workspaceName: t.workspaceName, ticket: t.ticket, title: t.title,
                   text: "Q3 summary is ready. Have a look", status: .done, kind: "note", at: t.at, question: nil, key: nil, view: nil)
        XCTAssertEqual(TicketTabRules.state(t), "Done")
    }

    func testTheTabCanBeTheFirstOne() throws {
        let name = "ticket-tab-tests"
        let d = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        d.set("tickets", forKey: "startTab")
        XCTAssertEqual(MainTab.first(d), .tickets)
    }
}
