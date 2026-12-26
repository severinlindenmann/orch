import XCTest

/// ORCH-6215 on the demo relay: swipe a workspace to the left for Read all and Hide, the line that brings hidden ones
/// back, and the same two in the long-press menu. Pictures go to the result bundle.
final class WorkspaceSwipeUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
    }
    private func launch(_ extra: [String] = [], reset: Bool = true) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", reset ? "YES" : "NO", "-relayMode", "mock", "-homeTab", "chats", "-seedPaired", "YES"] + extra
        app.launchEnvironment["ORCH_UITEST_TOAST_SECONDS"] = "20"
        app.launch()
        XCTAssertTrue(app.buttons["room-ws_pilatus001"].waitForExistence(timeout: 20))
        return app
    }
    private func swipe(_ row: XCUIElement) {
        let from = row.coordinate(withNormalizedOffset: CGVector(dx: 0.8, dy: 0.5))
        from.press(forDuration: 0.05, thenDragTo: from.withOffset(CGVector(dx: -190, dy: 0)))
    }
    private func gone(_ e: XCUIElement) -> Bool {
        XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: e)], timeout: 15) == .completed
    }

    func testSwipeReadAllAndHideAndBack() {
        let app = launch()
        let row = app.buttons["room-ws_pilatus001"]
        snap(app, "swipe-01-list")
        swipe(row)
        let hide = app.buttons["swipe-Hide"], read = app.buttons["swipe-Read all"]
        XCTAssertTrue(hide.waitForExistence(timeout: 10), "the swipe shows the buttons and does not open the workspace")
        XCTAssertTrue(read.exists)
        snap(app, "swipe-02-open")
        read.tap()
        let undo = app.buttons["workspace-undo"]
        XCTAssertTrue(undo.waitForExistence(timeout: 10))
        snap(app, "swipe-03-read-all")
        undo.tap()
        XCTAssertTrue(gone(undo))

        swipe(row)
        XCTAssertTrue(hide.waitForExistence(timeout: 10))
        XCTAssertTrue(read.exists, "Undo made it unread again")
        hide.tap()
        XCTAssertTrue(gone(row), "hidden")
        let line = app.buttons["hidden-line"]
        XCTAssertTrue(line.waitForExistence(timeout: 10))
        snap(app, "swipe-04-hidden")
        line.tap()
        let show = app.buttons["show-ws_pilatus001"]
        XCTAssertTrue(show.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["hidden-explain"].exists)
        snap(app, "swipe-05-hidden-open")
        show.tap()
        XCTAssertTrue(row.waitForExistence(timeout: 10), "back")
        XCTAssertTrue(gone(line), "nothing hidden: no line")
    }

    func testTheMenuHidesTheLastOneAndLeavesAWayBackAtLargeText() {
        let app = launch(["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityL"])
        let rows = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'room-'"))
        for n in 0..<6 where rows.count > 0 {
            rows.firstMatch.press(forDuration: 1.2)
            let hide = app.buttons["Hide on this phone"].firstMatch
            XCTAssertTrue(hide.waitForExistence(timeout: 10))
            if n == 0 { snap(app, "swipe-06-menu") }
            let left = rows.count
            hide.tap()
            let fewer = XCTNSPredicateExpectation(predicate: NSPredicate { _, _ in rows.count < left }, object: nil)
            XCTAssertEqual(XCTWaiter.wait(for: [fewer], timeout: 15), .completed)
        }
        XCTAssertTrue(app.staticTexts["workspaces-all-hidden"].waitForExistence(timeout: 10))
        snap(app, "swipe-07-all-hidden-large-text")
        let show = app.buttons["show-ws_pilatus001"]
        XCTAssertTrue(show.waitForExistence(timeout: 10), "the way back is open at once")
        show.tap()
        XCTAssertTrue(app.buttons["room-ws_pilatus001"].waitForExistence(timeout: 10))
    }
}
