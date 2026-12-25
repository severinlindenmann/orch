import XCTest
@testable import OrchMobile

/// ORCH-4238: the read marks are a store of their own, written in the background.
@MainActor
final class ReadMarksTests: XCTestCase {
    override func setUp() async throws { ReadMarks.flush(); UserDefaults.standard.removeObject(forKey: ReadMarks.key) }
    override func tearDown() async throws { ReadMarks.flush(); UserDefaults.standard.removeObject(forKey: ReadMarks.key) }

    private func mark(_ chat: String, _ at: String, in marks: ReadMarks) {
        var r = marks.state; r.markRead(chat, upTo: at); marks.set(r)
    }
    private var kept: [String: String]? { UserDefaults.standard.dictionary(forKey: ReadMarks.key) as? [String: String] }

    func testMarksAreWrittenAndReadAgain() {
        let marks = ReadMarks()
        mark("ws:a", "2026-12-25T10:00:00Z", in: marks)
        mark("ws:b", "2026-12-25T10:01:00Z", in: marks)
        ReadMarks.flush()
        XCTAssertEqual(kept, ["ws:a": "2026-12-25T10:00:00Z", "ws:b": "2026-12-25T10:01:00Z"])
        XCTAssertEqual(ReadMarks().state, marks.state)
    }

    func testASignOutLeavesNoMarkBehind() {
        let marks = ReadMarks()
        mark("ws:a", "2026-12-25T10:00:00Z", in: marks)
        marks.clear()
        ReadMarks.flush()
        XCTAssertNil(kept, "a write that was waiting does not bring the old marks back")
        XCTAssertEqual(marks.state, ReadState())
    }
}
