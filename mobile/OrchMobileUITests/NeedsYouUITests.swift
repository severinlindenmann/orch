import XCTest

/// ORCH-5922: Needs you is the first place in the bottom bar. Every workspace's questions and results to check; a
/// question is answered on its card, which then leaves. testAnswerOnTheCard writes the pictures when the folder exists.
final class NeedsYouUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func launch(_ extra: [String] = []) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-undoSeconds", "1"] + extra
        app.launch()
        return app
    }

    private func snap(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name; shot.lifetime = .keepAlways
        add(shot)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"] {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }

    func testAnswerOnTheCardAndOpenAResult() {
        let app = launch(["-mockReview", "YES"])
        let tab = app.tabBars.buttons["Needs you"]
        XCTAssertTrue(tab.waitForExistence(timeout: 15))
        XCTAssertTrue(tab.isSelected, "the app opens on it")
        XCTAssertEqual(app.tabBars.buttons.element(boundBy: 0).label, "Needs you")
        XCTAssertEqual(app.tabBars.buttons.element(boundBy: 1).label, "Tickets")
        XCTAssertEqual(app.tabBars.buttons.element(boundBy: 2).label, "Workspaces")
        XCTAssertFalse(app.tabBars.buttons["Start"].exists)
        XCTAssertTrue(app.buttons["needs-open-m_q1date0ts0000001"].waitForExistence(timeout: 10), "Pilatus' question")
        XCTAssertTrue(app.buttons["needs-open-m_q2friday00000002"].exists, "Reports' question")
        snap(app, "needs-1-list")
        let yes = app.buttons["request-option-yes"]
        app.revealWhole(yes); yes.tap()
        XCTAssertTrue(app.buttons["needs-open-m_q2friday00000002"].waitForNonExistence(timeout: 15), "answered: the card leaves")
        XCTAssertTrue(app.buttons["needs-open-m_q1date0ts0000001"].exists, "the other one stays")
        snap(app, "needs-2-answered")
        let result = app.buttons["needs-result-m_review000000001"]
        app.revealWhole(result); result.tap()
        XCTAssertTrue(app.descendants(matching: .any)["review-bar"].waitForExistence(timeout: 10), "the result opens with its Accept bar")
        app.buttons["chat-back"].tap()
        XCTAssertTrue(app.buttons["needs-open-m_q1date0ts0000001"].waitForExistence(timeout: 10), "Back returns to Needs you")
    }

    /// The dashboard and pinned pages of the old Start tab are a row on their workspace's screen.
    func testPinnedPagesAreOnTheirWorkspace() {
        let app = launch(["-open", "workspace:ws_reports001"])
        XCTAssertTrue(app.buttons["start-dashboard-ws_reports001"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["general-ws_reports001"].exists, "the chats sit under it")
        XCTAssertLessThan(app.buttons["start-dashboard-ws_reports001"].frame.maxY, app.buttons["general-ws_reports001"].frame.minY + 1,
                          "above General chat, never between two chats (ORCH-6216)")
        snap(app, "needs-4-pinned-row")
    }

    func testNothingNeedsYou() {
        let app = launch(["-mockEmpty", "YES"])
        XCTAssertTrue(app.staticTexts["needs-empty"].waitForExistence(timeout: 15))
        snap(app, "needs-3-empty")
    }

    /// ORCH-6361: a result is accepted on its card (with Undo), Next goes from one question to the next, and the empty
    /// list says what is going on.
    func testTheWholeWalk() {
        let app = launch(["-mockReview", "YES", "-mockWalk", "YES"])
        let accept = app.buttons["needs-accept-m_review000000001"], open = app.buttons["needs-open-m_q2friday00000002"]
        XCTAssertTrue(open.waitForExistence(timeout: 20))
        let why = app.descendants(matching: .any)["question-because"].firstMatch
        XCTAssertTrue(why.waitForExistence(timeout: 5)); XCTAssertTrue(why.label.hasPrefix("Suggested: TIMESTAMP. The old files"), why.label)
        snap(app, "walk-5-reason")
        app.revealWhole(accept)
        XCTAssertTrue(accept.waitForExistence(timeout: 15), "the picture is on the card, so it can be accepted")
        snap(app, "walk-1-result")
        accept.tap()
        let undo = app.buttons["undo-m_review000000001"]
        XCTAssertTrue(undo.waitForExistence(timeout: 3)); undo.tap()
        XCTAssertTrue(accept.waitForExistence(timeout: 5), "taken back")
        app.buttons["needs-preview-a_f15f15f15f16"].tap()
        XCTAssertTrue(app.buttons["artifact-close"].firstMatch.waitForExistence(timeout: 10) || app.buttons["Close"].firstMatch.exists)
        snap(app, "walk-1-full")
        (app.buttons["artifact-close"].exists ? app.buttons["artifact-close"] : app.buttons["Close"]).firstMatch.tap()
        XCTAssertTrue(accept.waitForExistence(timeout: 5)); accept.tap()
        XCTAssertTrue(undo.waitForExistence(timeout: 3))
        snap(app, "walk-1-undo")
        XCTAssertTrue(undo.waitForNonExistence(timeout: 15), "sent after its 5 seconds, and the card leaves")
        XCTAssertFalse(accept.exists)

        for _ in 0..<3 where !(open.exists && open.isHittable) { app.swipeDown() }
        open.tap()
        let yes = app.buttons["request-option-yes"]
        XCTAssertTrue(yes.waitForExistence(timeout: 10)); yes.tap()
        let next = app.buttons["next-bar-next"]
        XCTAssertTrue(next.waitForExistence(timeout: 15), "the next one that needs the person")
        XCTAssertTrue(app.descendants(matching: .any)["next-bar-words"].firstMatch.label.contains("1 more needs you"))
        snap(app, "walk-2-next")
        next.tap()
        let date = app.buttons["request-option-timestamp"]
        XCTAssertTrue(date.waitForExistence(timeout: 10), "Next opened the other question")
        app.revealWhole(date, margin: 120); date.tap()
        XCTAssertTrue(date.waitForNonExistence(timeout: 15))
        XCTAssertFalse(next.waitForExistence(timeout: 3), "nothing is left: no bar")
        app.buttons["chat-back"].tap()
        XCTAssertTrue(app.staticTexts["needs-empty"].waitForExistence(timeout: 10), "one Back returns to the list")
        let working = app.buttons["idle-t_walkwork1"]
        XCTAssertTrue(working.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["idle-t_walkdone1"].exists)
        snap(app, "walk-3-nothing")
        working.tap()
        XCTAssertTrue(app.buttons["chat-back"].waitForExistence(timeout: 10), "a tap opens the ticket")
    }
}
