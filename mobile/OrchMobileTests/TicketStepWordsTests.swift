import XCTest
@testable import OrchMobile

/// ORCH-6362: the words for a step and for a computer that is not reachable, one place for every screen.
final class TicketStepWordsTests: XCTestCase {
    private let now = ISO8601DateFormatter().date(from: "2026-12-27T09:06:00Z")!
    private var utc: Calendar { var c = Calendar(identifier: .gregorian); c.timeZone = TimeZone(identifier: "UTC")!; return c }
    private func view(_ steps: [(String, Bool)]) -> TicketSnapshot { TicketSnapshot(checklist: steps.map { .init(text: $0.0, done: $0.1) }) }

    func testAWorkingTicketSaysItsStep() {
        let v = view([("Open it", true), ("Read the\n export  file", false), ("Write", false), ("Send", false)])
        XCTAssertEqual(TicketStepWords.line(.working, view: v, reachable: true),
                       .init(words: "Working · step 2 of 4: Read the export file", tone: .working))
    }

    func testTheFirstOpenStepCountsAlsoWhenALaterOneIsDone() {
        XCTAssertEqual(TicketStepWords.step(view([("A", true), ("B", false), ("C", true)]))?.words, "step 2 of 3: B")
    }

    func testADeclinedStepDoesNotCount() throws {
        let json = #"{"checklist":[{"text":"A","done":false,"wont_do":true},{"text":"B","done":true},{"text":"C","done":false}]}"#
        let v = try JSONCoding.decoder.decode(TicketSnapshot.self, from: Data(json.utf8))
        XCTAssertTrue(v.checklist[0].wontDo)
        XCTAssertEqual(TicketStepWords.step(v)?.words, "step 2 of 2: C")
    }

    func testWithoutAStepItOnlySaysWorking() {
        for v in [nil, view([]), view([("A", true), ("B", true)])] {
            XCTAssertEqual(TicketStepWords.line(.working, view: v, reachable: true)?.words, "Working")
        }
        var cut = view([("A", true), ("B", false)]); cut.total = 60   // the page holds not all steps
        XCTAssertNil(TicketStepWords.step(cut))
    }

    func testNotReachableStandsInsteadOfWorkingAndOtherTicketsStay() {
        XCTAssertEqual(TicketStepWords.line(.working, view: view([("A", false)]), reachable: false),
                       .init(words: "Computer not reachable", tone: .notReachable))
        for s in TopicStatus.allCases where s != .working {
            XCTAssertNil(TicketStepWords.line(s, view: view([("A", false)]), reachable: false))
        }
    }

    func testItSaysSinceWhenAndWhenTheTextIsRead() {
        func words(_ iso: String?) -> String { TicketStepWords.waits(Presence.of(lastSeen: iso, now: now), now: now, calendar: utc) }
        XCTAssertEqual(words("2026-12-27T05:57:00Z"), "Not reachable since 05:57. It reads your text when it is back.")
        XCTAssertEqual(words("2026-12-26T18:40:00Z"), "Not reachable since yesterday 18:40. It reads your text when it is back.")
        XCTAssertEqual(words(nil), "Not reachable. It reads your text when it is back.")
    }

    func testOnlyAPhoneThatKnowsSaysNotReachable() {
        let old = "2026-12-27T05:57:00Z"
        func away(_ c: AppModel.Connection, _ seen: String?, asOf: Date?) -> Presence? {
            TicketStepWords.away(connection: c, lastSeen: seen, asOf: asOf, now: now)
        }
        XCTAssertNotNil(away(.ok, old, asOf: now))
        XCTAssertEqual(away(.ok, nil, asOf: now), .unknown)
        XCTAssertNil(away(.ok, "2026-12-27T09:03:00Z", asOf: now))
        XCTAssertNil(away(.unreachable, old, asOf: now), "the phone itself has no connection")
        XCTAssertNil(away(.checking, old, asOf: now), "nothing loaded yet")
        // out of the pocket: the last answer is three hours old, and the computer was there then
        XCTAssertNil(away(.ok, old, asOf: now.addingTimeInterval(-3 * 3600 - 8 * 60)))
    }
}
