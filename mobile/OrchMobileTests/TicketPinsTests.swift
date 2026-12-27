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

    func testTheFilterKeepsItsStatusesAndIsKept() throws {
        let all: [Ticket.Status] = [.needsYou, .review, .working, .waiting, .paused, .backlog, .done]
        XCTAssertEqual(all.filter(TicketFilter.all.keeps), all)
        XCTAssertEqual(all.filter(TicketFilter.open.keeps), Array(all.dropLast()))
        XCTAssertEqual(all.filter(TicketFilter.needsYou.keeps), [.needsYou])
        XCTAssertEqual(all.filter(TicketFilter.done.keeps), [.done])
        XCTAssertEqual(TicketFilter.allCases.map(\.title), ["All", "Open", "Needs your OK", "Ready for review", "Working", "Done"])
        XCTAssertEqual(TicketFilter(rawValue: "review"), .review, "the stored word")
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
        XCTAssertEqual(TicketTabRules.line(key: "PIL-31", workspace: "Pilatus"), "PIL-31 · Pilatus")
        XCTAssertEqual(TicketTabRules.line(key: nil, workspace: "Pilatus", time: "09:31"), "Pilatus · 09:31")
    }

    /// Today, Yesterday, then each day by its date, in the phone's own time zone; every ticket stays, in its order.
    func testTheListIsCutByDay() throws {
        var zurich = Calendar(identifier: .gregorian); zurich.timeZone = try XCTUnwrap(TimeZone(identifier: "Europe/Zurich"))
        let now = try XCTUnwrap(SharedISO.iso.date(from: "2026-12-26T09:34:00Z"))
        let recent = [ticket("t_a", at: "2026-12-26T08:31:00Z"), ticket("t_b", at: "2026-12-25T23:30:00Z"),   // 00:30 today in Zurich
                      ticket("t_c", at: "2026-12-25T16:20:00Z"), ticket("t_d", at: "2026-12-21T10:00:00Z"),
                      ticket("t_e", at: "2026-12-21T09:00:00.250Z"), ticket("t_f", at: "")]
        let days = TicketTabRules.days(recent, now: now, calendar: zurich)
        XCTAssertEqual(days.map(\.heading), ["Today", "Yesterday", "Mon 21 Dec", "Earlier"])
        XCTAssertEqual(days.map { $0.tickets.compactMap(\.ticket) }, [["t_a", "t_b"], ["t_c"], ["t_d", "t_e"], ["t_f"]])
        XCTAssertEqual(Set(days.map(\.id)).count, 4)
        XCTAssertEqual(TicketTabRules.days([], now: now, calendar: zurich), [])
    }

    func testTheTabCanBeTheFirstOne() throws {
        let name = "ticket-tab-tests"
        let d = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { d.removePersistentDomain(forName: name) }
        d.set("tickets", forKey: "startTab")
        XCTAssertEqual(MainTab.first(d), .tickets)
    }
}
