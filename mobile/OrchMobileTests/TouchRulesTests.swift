import XCTest
@testable import OrchMobile

/// ORCH-4236 (iPhone smooth 1b): swipe-back, waveform scrub direction, tap or hold on the mic, the field after an
/// answer, the search wait.
@MainActor
final class TouchRulesTests: XCTestCase {
    func testEdgeSwipeOnlyWithAScreenToGoBackTo() {
        XCTAssertTrue(EdgeSwipeRules.allows(depth: 2, transitioning: false))
        XCTAssertFalse(EdgeSwipeRules.allows(depth: 1, transitioning: false), "the root has nothing to go back to")
        XCTAssertFalse(EdgeSwipeRules.allows(depth: 3, transitioning: true), "never while a push or pop still moves")
    }

    func testWaveformScrubsOnlySideways() {
        XCTAssertTrue(ScrubRules.scrubs(CGSize(width: 12, height: 2)))
        XCTAssertTrue(ScrubRules.scrubs(CGSize(width: -12, height: 4)))
        XCTAssertFalse(ScrubRules.scrubs(CGSize(width: 2, height: 12)), "a vertical swipe scrolls the chat")
        XCTAssertFalse(ScrubRules.scrubs(CGSize(width: 8, height: -8)), "a diagonal swipe belongs to the scroll")
        XCTAssertEqual(ScrubRules.fraction(x: 50, width: 200), 0.25)
        XCTAssertEqual(ScrubRules.fraction(x: -10, width: 200), 0)
        XCTAssertEqual(ScrubRules.fraction(x: 260, width: 200), 1)
        XCTAssertEqual(ScrubRules.fraction(x: 10, width: 0), 1, "no division by zero")
    }

    func testMicTapOrHold() {
        XCTAssertTrue(ComposerRules.isTap(seconds: 0.05, moved: .zero))
        XCTAssertTrue(ComposerRules.isTap(seconds: 0.3, moved: CGSize(width: 5, height: -5)))
        XCTAssertFalse(ComposerRules.isTap(seconds: 0.6, moved: .zero), "a hold sends on release")
        XCTAssertFalse(ComposerRules.isTap(seconds: 0.1, moved: CGSize(width: -40, height: 0)), "a slide is not a tap")
    }

    func testFieldAfterAnAnswer() {
        XCTAssertFalse(ComposerRules.keepsTypedAfterAnswer(sent: "Make it blue", now: "Make it blue"), "unchanged: the draft comes back")
        XCTAssertFalse(ComposerRules.keepsTypedAfterAnswer(sent: "Make it blue", now: " Make it blue "))
        XCTAssertFalse(ComposerRules.keepsTypedAfterAnswer(sent: "Make it blue", now: ""))
        XCTAssertTrue(ComposerRules.keepsTypedAfterAnswer(sent: "Make it blue", now: "Make it blue, and"), "typed meanwhile stays")
    }

    func testSearchWaitsForAPause() {
        XCTAssertEqual(WorkspacesListRules.searchWait, .milliseconds(200))
        XCTAssertTrue(WorkspacesListRules.isBlank("  "))
        XCTAssertFalse(WorkspacesListRules.isBlank("pil"))
    }
}

/// ORCH-4239: which messages slide in.
final class ArrivalRulesTests: XCTestCase {
    func testOnlyRowsAddedAtTheEndOfAChatOnScreenSlideIn() {
        typealias R = ArrivalRules
        XCTAssertEqual(R.fresh(before: nil, now: ["a", "b"]), [], "the first load is simply there")
        XCTAssertEqual(R.fresh(before: [], now: ["a"]), ["a"], "the first message of an empty chat")
        XCTAssertEqual(R.fresh(before: ["a"], now: ["a", "b"]), ["b"])
        XCTAssertEqual(R.fresh(before: ["c"], now: ["a", "b", "c"]), [], "older messages above")
        XCTAssertEqual(R.fresh(before: ["a"], now: ["a", "b", "c", "d", "e"]), [], "a whole batch after a long time away")
        XCTAssertEqual(R.fresh(before: ["a", "queued"], now: ["a", "sent"]), [], "a row that only changed its id")
        XCTAssertEqual(R.fresh(before: ["a"], now: ["a"]), [])
    }

    func testAMessageSlidesInOnceAndAnotherChatStartsOver() {
        let arrivals = Arrivals()
        arrivals.note(chat: "one", rows: ["a"])
        arrivals.note(chat: "one", rows: ["a", "b"])
        arrivals.note(chat: "one", rows: ["a", "b"])   // drawn again before the row showed
        XCTAssertTrue(arrivals.isFresh("b"))
        arrivals.done("b")
        XCTAssertFalse(arrivals.isFresh("b"), "a lazy row that comes back is simply there")
        arrivals.note(chat: "two", rows: ["x", "y"])
        XCTAssertFalse(arrivals.isFresh("y"))
    }
}
