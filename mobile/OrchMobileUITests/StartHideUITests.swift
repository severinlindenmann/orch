import XCTest

/// Hide workspaces (ORCH-4525): on Start a swipe to the left or a long press hides a workspace, it stands under
/// Hidden (N) at the end, and Show brings it back. The pictures are kept in the result bundle.
final class StartHideUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }

    private func snap(_ app: XCUIApplication, _ name: String) {
        let picture = XCTAttachment(screenshot: app.screenshot())
        picture.name = name; picture.lifetime = .keepAlways
        add(picture)
    }

    func testHideBySwipeAndLongPressThenShow() {
        let app = XCUIApplication()
        app.launchArguments += ["-resetState", "YES", "-relayMode", "mock", "-seedPaired", "YES", "-undoSeconds", "1"]
        app.launch()
        let start = app.tabBars.buttons["Start"]
        XCTAssertTrue(start.waitForExistence(timeout: 15)); start.tap()
        let reports = app.staticTexts["Reports"].firstMatch, pilatus = app.staticTexts["Pilatus Workspace"].firstMatch
        XCTAssertTrue(reports.waitForExistence(timeout: 10)); XCTAssertTrue(pilatus.exists)
        let hidden = app.buttons["start-hidden"]
        XCTAssertFalse(hidden.exists, "nothing hidden: no Hidden")

        // a short swipe shows Hide, a long one hides
        let from = reports.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        from.press(forDuration: 0.05, thenDragTo: from.withOffset(CGVector(dx: -80, dy: 0)), withVelocity: .slow, thenHoldForDuration: 0.3)
        snap(app, "start-1-swiped")
        let far = app.coordinate(withNormalizedOffset: CGVector(dx: 0.02, dy: 0)).withOffset(CGVector(dx: 0, dy: reports.frame.midY))
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0)).withOffset(CGVector(dx: 0, dy: reports.frame.midY))
            .press(forDuration: 0.05, thenDragTo: far)
        XCTAssertTrue(hidden.waitForExistence(timeout: 5), "the long swipe hides")
        XCTAssertEqual(hidden.label, "Hidden (1)")
        XCTAssertFalse(reports.exists, "Hidden is closed at first")

        pilatus.press(forDuration: 1.2)
        let hide = app.buttons["Hide"].firstMatch
        XCTAssertTrue(hide.waitForExistence(timeout: 5)); snap(app, "start-2-long-press"); hide.tap()
        XCTAssertTrue(app.buttons["Hidden (2)"].waitForExistence(timeout: 5))
        snap(app, "start-3-hidden")

        hidden.tap()
        let showReports = app.buttons["start-show-ws_reports001"], showPilatus = app.buttons["start-show-ws_pilatus001"]
        XCTAssertTrue(showReports.waitForExistence(timeout: 5)); XCTAssertTrue(showPilatus.exists)
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Open dashboard of Reports'")).firstMatch.exists, "a hidden workspace still opens")
        snap(app, "start-4-hidden-open")
        showReports.tap(); XCTAssertTrue(app.buttons["Hidden (1)"].waitForExistence(timeout: 5))
        showPilatus.tap(); XCTAssertTrue(hidden.waitForNonExistence(timeout: 5), "all shown again")
        XCTAssertTrue(reports.exists); XCTAssertTrue(pilatus.exists)
    }
}
