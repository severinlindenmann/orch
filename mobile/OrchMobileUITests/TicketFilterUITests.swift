import XCTest

/// ORCH-6353 on the demo relay: the filter on the Tickets page, kept over a restart; an empty page names it; a hidden
/// workspace is not listed, and the search says so.
final class TicketFilterUITests: XCTestCase {
    override func setUp() { continueAfterFailure = false }
    private func snap(_ app: XCUIApplication, _ name: String) {
        let a = XCTAttachment(screenshot: app.screenshot()); a.name = name; a.lifetime = .keepAlways; add(a)
        if let dir = ProcessInfo.processInfo.environment["ORCH_DRAFT_SHOTS"] {
            try? app.screenshot().pngRepresentation.write(to: URL(fileURLWithPath: dir).appendingPathComponent("\(name).png"))
        }
    }
    private func launch(reset: Bool) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-resetState", reset ? "YES" : "NO", "-relayMode", "mock", "-seedPaired", "YES", "-startTab", "tickets"]
        app.launch()
        XCTAssertTrue(app.buttons["tickets-filter-all"].waitForExistence(timeout: 20))
        return app
    }

    func testTheFilterStaysAndAHiddenWorkspaceIsOnlyFound() {
        var app = launch(reset: true)
        let rows = { (ws: String) in app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH %@", "tickets-recent-" + ws)) }
        XCTAssertTrue(rows("ws_pilatus001").firstMatch.waitForExistence(timeout: 15)); XCTAssertTrue(rows("ws_reports001").firstMatch.exists)
        let finished = app.staticTexts["Q3 summary for the board"]
        XCTAssertTrue(finished.exists)
        snap(app, "ticket-filter-1-all")
        app.buttons["tickets-filter-active"].tap()
        XCTAssertTrue(finished.waitForNonExistence(timeout: 10), "a finished one is not active")
        snap(app, "ticket-filter-2-active")

        app.terminate(); app = launch(reset: false)
        XCTAssertTrue(app.buttons["tickets-filter-active"].isSelected, "the choice is the default now")
        XCTAssertTrue(rows("ws_pilatus001").firstMatch.waitForExistence(timeout: 15)); XCTAssertFalse(app.staticTexts["Q3 summary for the board"].exists)

        // hide the workspace: gone from the page, found by the search
        app.tabBars.buttons["Workspaces"].tap()
        let room = app.buttons["room-ws_pilatus001"]
        XCTAssertTrue(room.waitForExistence(timeout: 15)); room.press(forDuration: 1.2)
        let hide = app.buttons["Hide on this phone"].firstMatch
        XCTAssertTrue(hide.waitForExistence(timeout: 10)); hide.tap()
        XCTAssertTrue(room.waitForNonExistence(timeout: 15))
        app.tabBars.buttons["Tickets"].tap()
        XCTAssertTrue(rows("ws_pilatus001").firstMatch.waitForNonExistence(timeout: 10)); XCTAssertTrue(rows("ws_reports001").firstMatch.exists)
        snap(app, "ticket-filter-3-hidden-workspace")
        let search = app.textFields["ticket-search"]
        search.tap(); search.typeText("Rename")
        let hit = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'tickets-here-ws_pilatus001'")).firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 15)); XCTAssertTrue(hit.label.contains("hidden on this phone"), hit.label)
        snap(app, "ticket-filter-4-search")
    }

    func testAnEmptyPageNamesTheFilterAndGoesBack() {
        let app = launch(reset: true)
        app.tabBars.buttons["Workspaces"].tap()
        for ws in ["ws_pilatus001", "ws_reports001"] {
            let room = app.buttons["room-\(ws)"]
            XCTAssertTrue(room.waitForExistence(timeout: 15)); room.press(forDuration: 1.2)
            let all = app.buttons["Read all"].firstMatch
            XCTAssertTrue(all.waitForExistence(timeout: 10)); all.tap()
            XCTAssertTrue(app.buttons["workspace-undo"].waitForExistence(timeout: 10))
        }
        app.tabBars.buttons["Tickets"].tap()
        app.buttons["tickets-filter-needs"].tap()
        XCTAssertTrue(app.staticTexts["tickets-filtered-out"].waitForExistence(timeout: 10))
        snap(app, "ticket-filter-5-empty")
        app.buttons["tickets-show-all"].tap()
        XCTAssertTrue(app.buttons["tickets-filter-all"].isSelected)
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'tickets-recent-'")).firstMatch.waitForExistence(timeout: 10))
    }
}
