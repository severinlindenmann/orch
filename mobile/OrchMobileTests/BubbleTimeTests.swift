import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6572
@MainActor final class BubbleTimeTests: XCTestCase {
    func testABubbleUnderADayHeadingSaysTheTime() throws {
        let now = try XCTUnwrap(ISO8601DateFormatter().date(from: "2026-11-06T12:00:00Z"))
        let old = "2026-11-01T11:20:00Z"
        XCTAssertEqual(ChatBuilder.bubbleTime(old, underDayHeading: true, now: now), ShellTime.clock(try XCTUnwrap(ShellTime.date(old))))
        XCTAssertEqual(ChatBuilder.bubbleTime(old, underDayHeading: false, now: now), ChatBuilder.timeText(old, now: now), "a group room has no day headings")
    }
}
