import SwiftUI
import XCTest
@testable import OrchMobile

/// ORCH-6572
@MainActor final class AnswerLengthTests: XCTestCase {
    func testAnOwnAnswerThatIsTooLongSaysSo() {
        XCTAssertNil(AnswerFiles.counter("Yes", names: [], card: nil))
        XCTAssertEqual(AnswerFiles.counter(String(repeating: "a", count: 1900), names: [], card: nil)?.over, false)
        let long = AnswerFiles.counter(String(repeating: "a", count: 2100), names: [], card: nil)
        XCTAssertEqual(long?.words, "2100/2000 · only the first 2000 characters are sent")
        let room = AnswerFiles.room(names: ["plan.pdf"], card: nil)
        let typed = String(repeating: "a", count: room)
        XCTAssertTrue(AnswerFiles.words(typed, names: ["plan.pdf"]).hasPrefix(typed + "\n"), "what is said to fit goes out whole")
        XCTAssertEqual(AnswerFiles.counter(typed + "b", names: ["plan.pdf"], card: nil)?.over, true)
    }
}
