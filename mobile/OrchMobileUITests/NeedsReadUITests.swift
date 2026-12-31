import XCTest

/// ORCH-6352 on the demo relay: Read all on a workspace and Mark as read on a card empty Needs you and its red number; the
/// line at the end shows them again, and in the ticket the question still stands with its buttons.
final class NeedsReadUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"] {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }

    func testReadAllAndMarkAsReadEmptyNeedsYou() {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-mockReview", "YES"]
        app.launchEnvironment["ORCH_UITEST_TOAST_SECONDS"] = "20"
        app.launch()
        let question = app.buttons["needs-open-m_q1date0ts0000001"], other = app.buttons["needs-open-m_q2friday00000002"]
        XCTAssertTrue(question.waitForExistence(timeout: 20)); XCTAssertTrue(other.exists)
        snap(app, "needs-read-1-before")

        // one ticket, from its card
        let read = app.buttons["needs-read-m_q2friday00000002"]
        app.revealWhole(read); read.tap()
        XCTAssertTrue(other.waitForNonExistence(timeout: 15), "off the list")
        XCTAssertTrue(app.buttons["read-undo"].waitForExistence(timeout: 10))
        app.buttons["read-undo"].tap()
        XCTAssertTrue(other.waitForExistence(timeout: 15), "Undo brings it back")

        // a whole workspace, by Read all
        app.tabBars.buttons["Workspaces"].tap()
        let row = app.buttons["room-ws_pilatus001"]
        XCTAssertTrue(row.waitForExistence(timeout: 15))
        row.press(forDuration: 1.2)
        let all = app.buttons["Read all"].firstMatch
        XCTAssertTrue(all.waitForExistence(timeout: 10)); all.tap()
        XCTAssertTrue(app.buttons["workspace-undo"].waitForExistence(timeout: 10))
        app.tabBars.buttons["Needs you"].tap()
        XCTAssertTrue(question.waitForNonExistence(timeout: 15), "its question is off the list")
        XCTAssertFalse(app.buttons["needs-result-m_review000000001"].exists, "and its result")
        XCTAssertTrue(other.exists, "the other workspace stays")
        let line = app.buttons["needs-read-line"]
        XCTAssertTrue(line.waitForExistence(timeout: 10)); XCTAssertTrue(line.label.contains("2 read, still open"), line.label)
        snap(app, "needs-read-2-after")
        app.revealWhole(line); line.tap()
        XCTAssertTrue(question.waitForExistence(timeout: 10), "nothing is lost")
        app.revealWhole(question)
        snap(app, "needs-read-3-shown-again")
        question.tap()
        XCTAssertTrue(app.buttons["chat-back"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["DATE or TIMESTAMP?"].firstMatch.waitForExistence(timeout: 10), "the question still stands in its ticket")
        snap(app, "needs-read-4-ticket")
    }
}
